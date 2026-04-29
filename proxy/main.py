import asyncio
import json
import logging
import os
import signal
import time
from pathlib import Path

import boto3
import httpx
import tiktoken
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import Response

app = FastAPI()
log = logging.getLogger(__name__)

# ── config ────────────────────────────────────────────────────────────────────
BUDGET_TABLE   = os.environ["BUDGET_TABLE"]
SNS_TOPIC_ARN  = os.environ["SNS_TOPIC_ARN"]
TEAM_ID        = os.environ["TEAM_ID"]               # injected by webhook
SESSION_ID     = os.environ.get("SESSION_ID", "default")
UPSTREAM_URL   = os.environ.get("ENFORCER_UPSTREAM_URL", "https://api.openai.com")
STATE_FILE     = Path(os.environ.get("ENFORCER_STATE_PATH", "/var/enforcer/state.json"))

dynamo      = boto3.resource("dynamodb")
sns         = boto3.client("sns")
cw          = boto3.client("cloudwatch")
bedrock_rt  = boto3.client("bedrock-runtime")
enc         = tiktoken.get_encoding("cl100k_base")   # covers GPT-4 + Claude

# ── state helpers ─────────────────────────────────────────────────────────────
def _load_state() -> dict:
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text())
    return {"tokens_used": 0, "status": "active", "calls": 0}

def _save_state(s: dict) -> None:
    STATE_FILE.write_text(json.dumps(s))

def _get_budget() -> int:
    table = dynamo.Table(BUDGET_TABLE)
    item  = table.get_item(Key={"team_id": TEAM_ID}).get("Item", {})
    return int(item.get("token_budget", 100_000))

def _count_tokens(payload: dict) -> int:
    """Rough estimate before the call — actual counted from response."""
    messages = payload.get("messages", [])
    parts: list[str] = []
    for m in messages:
        content = m.get("content", "")
        if isinstance(content, str):
            parts.append(content)
        elif isinstance(content, list):
            # Nova / Converse block format: [{"text": "..."}]
            parts.extend(block.get("text", "") for block in content if isinstance(block, dict))
    return len(enc.encode(" ".join(parts)))

def _count_response_tokens(body: dict) -> int:
    usage = body.get("usage", {})
    # OpenAI: total_tokens
    # Anthropic Messages API (snake_case): input_tokens + output_tokens
    # Bedrock Converse API (camelCase): inputTokens + outputTokens
    return (
        usage.get("total_tokens")
        or usage.get("input_tokens", 0) + usage.get("output_tokens", 0)
        or usage.get("inputTokens", 0) + usage.get("outputTokens", 0)
    )

def _publish_breach(state: dict, budget: int) -> None:
    sns.publish(
        TopicArn=SNS_TOPIC_ARN,
        Subject=f"Budget breach: {TEAM_ID}/{SESSION_ID}",
        Message=json.dumps({
            "team_id":     TEAM_ID,
            "session_id":  SESSION_ID,
            "tokens_used": state["tokens_used"],
            "budget":      budget,
            "timestamp":   time.time(),
        }),
    )
    cw.put_metric_data(
        Namespace="LlmBudgetEnforcer",
        MetricData=[{
            "MetricName": "BudgetBreach",
            "Dimensions": [
                {"Name": "TeamId",    "Value": TEAM_ID},
                {"Name": "SessionId", "Value": SESSION_ID},
            ],
            "Value": 1,
            "Unit":  "Count",
        }],
    )

def _emit_token_metric(tokens: int) -> None:
    cw.put_metric_data(
        Namespace="LlmBudgetEnforcer",
        MetricData=[{
            "MetricName": "TokensConsumed",
            "Dimensions": [{"Name": "TeamId", "Value": TEAM_ID}],
            "Value": tokens,
            "Unit":  "Count",
        }],
    )

# ── proxy endpoint (OpenAI-compatible) ───────────────────────────────────────
@app.post("/v1/{path:path}")
async def proxy(path: str, request: Request) -> Response:
    state  = _load_state()
    budget = _get_budget()

    if state["status"] == "terminated":
        raise HTTPException(status_code=429, detail={
            "error":       "session_budget_exhausted",
            "tokens_used": state["tokens_used"],
            "budget":      budget,
        })

    body_bytes = await request.body()
    payload    = json.loads(body_bytes)

    # pre-call estimate — blocks runaway calls before they hit upstream
    estimate = _count_tokens(payload)
    if state["tokens_used"] + estimate > budget:
        state["status"] = "terminated"
        _save_state(state)
        _publish_breach(state, budget)
        raise HTTPException(status_code=429, detail={
            "error":    "budget_would_be_exceeded",
            "estimate": estimate,
            "budget":   budget,
        })

    target_url = f"{UPSTREAM_URL}/v1/{path}"
    headers    = {k: v for k, v in request.headers.items()
                  if k.lower() not in ("host", "content-length")}

    async with httpx.AsyncClient(timeout=120) as client:
        upstream = await client.post(target_url, content=body_bytes, headers=headers)

    # count actual tokens from response
    try:
        resp_body   = upstream.json()
        actual_toks = _count_response_tokens(resp_body)
    except (json.JSONDecodeError, ValueError):
        log.warning("could not parse upstream response as JSON; falling back to estimate")
        actual_toks = estimate

    state["tokens_used"] += actual_toks or estimate
    state["calls"]        = state.get("calls", 0) + 1
    state["last_call_ts"] = time.time()

    if state["tokens_used"] >= budget:
        state["status"] = "terminated"
        _publish_breach(state, budget)

    _save_state(state)
    _emit_token_metric(actual_toks or estimate)

    # forward the upstream status code faithfully (4xx/5xx pass through)
    return Response(
        content=upstream.content,
        status_code=upstream.status_code,
        headers=dict(upstream.headers),
        media_type=upstream.headers.get("content-type"),
    )


@app.post("/bedrock/invoke/{model_id:path}")
async def bedrock_invoke(model_id: str, request: Request) -> dict:
    state  = _load_state()
    budget = _get_budget()

    if state["status"] == "terminated":
        raise HTTPException(status_code=429, detail={
            "error":       "session_budget_exhausted",
            "tokens_used": state["tokens_used"],
            "budget":      budget,
        })

    body_bytes = await request.body()
    payload    = json.loads(body_bytes)
    estimate   = _count_tokens(payload)

    if state["tokens_used"] + estimate > budget:
        state["status"] = "terminated"
        _save_state(state)
        _publish_breach(state, budget)
        raise HTTPException(status_code=429, detail={
            "error":    "budget_would_be_exceeded",
            "estimate": estimate,
            "budget":   budget,
        })

    response = await asyncio.to_thread(
        bedrock_rt.invoke_model,
        modelId=model_id,
        body=body_bytes,
        contentType="application/json",
        accept="application/json",
    )
    resp_body   = json.loads(response["body"].read())
    actual_toks = _count_response_tokens(resp_body) or estimate

    state["tokens_used"] += actual_toks
    state["calls"]        = state.get("calls", 0) + 1
    state["last_call_ts"] = time.time()

    if state["tokens_used"] >= budget:
        state["status"] = "terminated"
        _publish_breach(state, budget)

    _save_state(state)
    _emit_token_metric(actual_toks)
    return resp_body


@app.post("/bedrock/converse/{model_id:path}")
async def bedrock_converse(model_id: str, request: Request) -> dict:
    state  = _load_state()
    budget = _get_budget()

    if state["status"] == "terminated":
        raise HTTPException(status_code=429, detail={
            "error":       "session_budget_exhausted",
            "tokens_used": state["tokens_used"],
            "budget":      budget,
        })

    body_bytes = await request.body()
    payload    = json.loads(body_bytes)
    estimate   = _count_tokens(payload)

    if state["tokens_used"] + estimate > budget:
        state["status"] = "terminated"
        _save_state(state)
        _publish_breach(state, budget)
        raise HTTPException(status_code=429, detail={
            "error":    "budget_would_be_exceeded",
            "estimate": estimate,
            "budget":   budget,
        })

    response = await asyncio.to_thread(
        bedrock_rt.converse,
        modelId=model_id,
        **payload,
    )
    actual_toks = _count_response_tokens(response) or estimate

    state["tokens_used"] += actual_toks
    state["calls"]        = state.get("calls", 0) + 1
    state["last_call_ts"] = time.time()

    if state["tokens_used"] >= budget:
        state["status"] = "terminated"
        _publish_breach(state, budget)

    _save_state(state)
    _emit_token_metric(actual_toks)
    return response["output"]


@app.get("/healthz")
def health() -> dict:
    return {"status": "ok", "state": _load_state()}


@app.post("/shutdown")
def shutdown() -> dict:
    """Signal the proxy to exit — used by Job pods so the sidecar terminates with the main container."""
    os.kill(os.getpid(), signal.SIGTERM)
    return {"status": "shutting_down"}
