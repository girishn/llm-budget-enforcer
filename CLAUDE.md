# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is
A Kubernetes sidecar proxy (Python/FastAPI) that intercepts LLM API calls, counts tokens in real-time,
and enforces per-session token budgets. Injected automatically via a mutating admission webhook.

## Stack
- Python 3.13 + FastAPI + uvicorn + httpx + tiktoken + boto3 (managed via uv)
- Kubernetes (EKS) — sidecar pattern, mutating webhook
- Terraform — AWS DynamoDB, SNS, CloudWatch, IAM/IRSA
- Docker — non-root user, multi-stage builds

## Directory layout
```
proxy/      FastAPI sidecar — token counting, budget enforcement, state I/O
webhook/    Mutating admission webhook server — injects proxy sidecar into pods
k8s/        Kubernetes manifests — MutatingWebhookConfiguration, RBAC, Service
terraform/  AWS infra — DynamoDB (budget state), SNS (alerts), CloudWatch, IAM/IRSA
```

## Architecture — how components interact
1. **Admission path**: A pod is created → webhook server (`webhook/`) intercepts the AdmissionReview, mutates the pod spec to inject the `proxy/` container as a sidecar, and returns Allowed (never Deny).
2. **Proxy request path**: Application container sends LLM API calls to the proxy sidecar (localhost). The proxy counts prompt+completion tokens via tiktoken, updates `/var/enforcer/state.json`, checks the per-session budget, and either forwards the request (httpx) or returns 429.
3. **State**: Local token counts live in `/var/enforcer/state.json` on a Memory-backed emptyDir (pod-scoped). Budget limits are read from a DynamoDB table (keyed on session/pod ID). AWS calls use Pod Identity — no credentials in code.
4. **Alerting**: When a budget is exhausted or a threshold is crossed, the proxy publishes to SNS; CloudWatch metrics are emitted for every proxied request.

## Commands
Developer scripts live in `scripts/` and are run via `uv run scripts/<name>.py`. No `make` required.

```bash
uv run scripts/test.py                        # full test suite
uv run scripts/test.py proxy/tests/test_foo.py::test_bar  # single test
uv run scripts/lint.py                        # ruff check + mypy
uv run scripts/fmt.py                         # ruff format
uv run scripts/ecr_setup.py                   # create ECR repos + docker login (run once per session)
uv run scripts/docker_build.py                             # build proxy image
REGISTRY=<ecr-uri> uv run scripts/docker_build.py         # build with registry prefix
REGISTRY=<ecr-uri> uv run scripts/deploy.py               # set ECR URIs in kustomization + kubectl apply k8s/
REGISTRY=<ecr-uri> uv run scripts/deploy.py --test-pods   # same for test-pods/k8s/
uv run scripts/tf_validate.py                 # terraform validate + tflint
uv run scripts/tf_plan.py                     # terraform plan
```

Dependencies managed via `pyproject.toml` + `uv.lock`. Use `uv sync --frozen` in CI and Docker builds; `uv sync` locally to install/update. Add runtime deps with `uv add <pkg>`, dev deps with `uv add --dev <pkg>`. Never use `pip install` directly.

## Key design constraints
- Webhook `failurePolicy` **must** be `Ignore` — never block pod creation on enforcer failure.
- State file path: `/var/enforcer/state.json` on an `emptyDir` volume with `medium: Memory`.
- AWS auth: Pod Identity (EKS Pod Identity Association) only — no static credentials, no instance profiles.
- All Terraform resources must have `var.tags` applied.
- Python: type hints on all function signatures; no bare `except` clauses.

## AWS conventions
- Region: `ap-southeast-2`
- Resource name prefix: `var.name_prefix`
- Terraform state backend: S3 + DynamoDB lock (configured in `backend.tf`)

## Testing conventions
- Python: `pytest` with `moto` for AWS service mocking
- Terraform: run `terraform validate` then `tflint` before any `terraform plan`

## README.md is a living document
**Keep README.md current with every change.** When you add, remove, or rename a file, command, variable, or step — update README.md in the same response. Specifically:
- New directory or component → add it to the Repository layout section
- New env var or Terraform variable → add it to the Configuration table or the relevant step
- New setup step → add it to End-to-end setup in the correct order
- Component marked "under active development" → remove the note once it is implemented
The README is the primary guide for anyone setting up the project; stale steps waste more time than writing them.
