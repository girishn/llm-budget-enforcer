"""Mutating Admission Webhook — injects the llm-budget-enforcer proxy sidecar into pods.

Listens on HTTPS :8443 at /mutate. Injects the proxy container + an emptyDir
volume into any pod that doesn't already have the sidecar. Never denies admission.
"""
import base64
import json
import logging
import os

from fastapi import FastAPI, Request, Response

app = FastAPI()
logging.basicConfig(level=logging.INFO)
log = logging.getLogger(__name__)

SIDECAR_IMAGE   = os.environ["SIDECAR_IMAGE"]
DYNAMODB_TABLE  = os.environ["ENFORCER_DYNAMODB_TABLE"]
SNS_TOPIC_ARN   = os.environ["ENFORCER_SNS_TOPIC_ARN"]
STATE_PATH      = os.environ.get("ENFORCER_STATE_PATH", "/var/enforcer/state.json")
AWS_REGION      = os.environ.get("ENFORCER_AWS_REGION", "us-east-1")
SIDECAR_NAME    = "llm-budget-enforcer-proxy"
STATE_VOLUME    = "enforcer-state"


def _already_injected(pod_spec: dict) -> bool:
    containers = pod_spec.get("initContainers", []) + pod_spec.get("containers", [])
    return any(c.get("name") == SIDECAR_NAME for c in containers)


def _team_id(pod_meta: dict) -> str:
    annotations = pod_meta.get("annotations") or {}
    labels      = pod_meta.get("labels") or {}
    return (
        annotations.get("llm-budget-enforcer/team-id")
        or labels.get("app")
        or pod_meta.get("generateName", "unknown").rstrip("-")
    )


def _build_patch(pod: dict) -> list[dict]:
    meta = pod.get("metadata", {})
    spec = pod.get("spec", {})
    team = _team_id(meta)

    sidecar = {
        "name":  SIDECAR_NAME,
        "image": SIDECAR_IMAGE,
        "env": [
            {"name": "BUDGET_TABLE",        "value": DYNAMODB_TABLE},
            {"name": "SNS_TOPIC_ARN",       "value": SNS_TOPIC_ARN},
            {"name": "TEAM_ID",             "value": team},
            {"name": "ENFORCER_STATE_PATH", "value": STATE_PATH},
            {"name": "AWS_DEFAULT_REGION",  "value": AWS_REGION},
        ],
        "volumeMounts": [
            {"name": STATE_VOLUME, "mountPath": "/var/enforcer"},
        ],
        "resources": {
            "requests": {"cpu": "50m",  "memory": "64Mi"},
            "limits":   {"cpu": "100m", "memory": "128Mi"},
        },
        "ports": [{"containerPort": 8080}],
    }

    volume = {
        "name":     STATE_VOLUME,
        "emptyDir": {"medium": "Memory"},
    }

    ops: list[dict] = []

    if not spec.get("containers"):
        ops.append({"op": "add", "path": "/spec/containers", "value": [sidecar]})
    else:
        ops.append({"op": "add", "path": "/spec/containers/-", "value": sidecar})

    if not spec.get("volumes"):
        ops.append({"op": "add", "path": "/spec/volumes", "value": [volume]})
    else:
        ops.append({"op": "add", "path": "/spec/volumes/-", "value": volume})

    return ops


def _admit(review: dict) -> dict:
    request  = review.get("request", {})
    uid      = request.get("uid", "")
    obj      = request.get("object", {})
    pod_spec = obj.get("spec", {})
    pod_meta = obj.get("metadata", {})

    if _already_injected(pod_spec):
        log.info("pod %s already has sidecar — skipping", pod_meta.get("name") or pod_meta.get("generateName"))
        return {"uid": uid, "allowed": True}

    patch     = _build_patch(obj)
    patch_b64 = base64.b64encode(json.dumps(patch).encode()).decode()
    log.info(
        "injecting sidecar into pod %s (team=%s)",
        pod_meta.get("name") or pod_meta.get("generateName"),
        _team_id(pod_meta),
    )
    return {
        "uid":             uid,
        "allowed":         True,
        "patchType":       "JSONPatch",
        "patch":           patch_b64,
    }


@app.post("/mutate")
async def mutate(request: Request) -> Response:
    body   = await request.json()
    result = _admit(body)
    response_body = {
        "apiVersion": "admission.k8s.io/v1",
        "kind":       "AdmissionReview",
        "response":   result,
    }
    return Response(content=json.dumps(response_body), media_type="application/json")


@app.get("/healthz")
def health() -> dict:
    return {"status": "ok"}
