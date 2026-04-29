"""
E2E test client for llm-budget-enforcer proxy injection.

Phase (a) — direct Bedrock call (~20 tokens, $0.00001)
  Confirms: Pod Identity works, Bedrock reachable, IAM policy correct.

Phase (b) — proxy call via injected sidecar (~20 tokens, $0.00001)
  Confirms: sidecar injected, /bedrock/invoke route exists, forwarding works.

Phase (c) — budget exhaustion (≤10 calls, ~$0.0001 total)
  Confirms: token counting, state file, 429 enforcement all working.

Total cost per run: < $0.01
"""
import json
import os
import sys
import time

import boto3
import httpx

AWS_REGION    = os.environ["AWS_REGION"]
MODEL_ID      = os.environ["BEDROCK_MODEL_ID"]
PROXY_URL     = os.environ["PROXY_URL"]
TEAM_ID       = os.environ["TEAM_ID"]
MAX_TOKENS    = int(os.environ.get("MAX_TOKENS", "10"))


def _request_body(prompt: str) -> bytes:
    return json.dumps({
        "messages": [{"role": "user", "content": [{"text": prompt}]}],
        "inferenceConfig": {"maxTokens": MAX_TOKENS},
    }).encode()


def _response_text(body: dict) -> str:
    return body["output"]["message"]["content"][0]["text"]


def phase_a_direct_bedrock() -> None:
    print("[a] Direct Bedrock call ...")
    client   = boto3.client("bedrock-runtime", region_name=AWS_REGION)
    response = client.invoke_model(
        modelId=MODEL_ID,
        body=_request_body("Reply with one word: ok"),
        contentType="application/json",
        accept="application/json",
    )
    body = json.loads(response["body"].read())
    text = _response_text(body)
    print(f"[a] PASS — Bedrock responded: {text!r}")


def phase_b_proxy_call() -> None:
    print("[b] Proxy call via sidecar ...")
    with httpx.Client(timeout=60) as client:
        response = client.post(
            f"{PROXY_URL}/bedrock/invoke/{MODEL_ID}",
            content=_request_body("Reply with one word: ok"),
            headers={"Content-Type": "application/json"},
        )
    if response.status_code != 200:
        print(f"[b] FAIL — expected 200, got {response.status_code}: {response.text}")
        sys.exit(1)
    body = response.json()
    text = _response_text(body)
    print(f"[b] PASS — proxy responded: {text!r}")


def phase_c_budget_exhaustion() -> None:
    print("[c] Budget exhaustion ...")
    with httpx.Client(timeout=60) as client:
        for attempt in range(1, 51):
            response = client.post(
                f"{PROXY_URL}/bedrock/invoke/{MODEL_ID}",
                content=_request_body("Reply with one word: ok"),
                headers={"Content-Type": "application/json"},
            )
            if response.status_code == 429:
                print(f"[c] PASS — 429 received on attempt {attempt}")
                return
            if response.status_code != 200:
                print(f"[c] FAIL — unexpected {response.status_code}: {response.text}")
                sys.exit(1)
            print(f"[c]   attempt {attempt}: 200 OK")
    print("[c] FAIL — never received 429 after 50 attempts")
    sys.exit(1)


def wait_for_proxy(timeout: int = 30) -> None:
    """Poll /healthz until the proxy sidecar is ready or timeout is reached."""
    deadline = time.time() + timeout
    while True:
        try:
            r = httpx.get(f"{PROXY_URL}/healthz", timeout=2)
            if r.status_code == 200:
                return
        except httpx.TransportError:
            pass
        if time.time() >= deadline:
            print(f"[startup] FAIL — proxy not ready after {timeout}s")
            sys.exit(1)
        time.sleep(1)


def shutdown_proxy() -> None:
    """Tell the proxy sidecar to exit so the Job pod can complete."""
    try:
        httpx.post(f"{PROXY_URL}/shutdown", timeout=5)
    except httpx.TransportError:
        pass  # process already exiting is fine


def main() -> None:
    print(f"llm-budget-enforcer e2e — team={TEAM_ID}  model={MODEL_ID}  max_tokens={MAX_TOKENS}")
    wait_for_proxy()
    phase_a_direct_bedrock()
    phase_b_proxy_call()
    phase_c_budget_exhaustion()
    print("\nAll phases PASSED.")
    shutdown_proxy()


if __name__ == "__main__":
    main()
