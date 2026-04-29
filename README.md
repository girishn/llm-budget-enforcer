# LLM Budget Enforcer

A Kubernetes sidecar proxy that enforces per-session token budgets on LLM API calls — automatically injected into pods via a mutating admission webhook, with no changes required to application code.

## Why

When running AI agents at scale, a single runaway session can consume thousands of dollars of API quota before anyone notices. LLM Budget Enforcer intercepts every LLM call at the network layer, counts tokens in real time, and hard-stops sessions that exceed their budget — without touching application code.

## How it works

When a pod is created in a labelled namespace, the admission webhook injects the proxy sidecar before the pod is scheduled. The proxy then intercepts every LLM API call at runtime.

```mermaid
flowchart TD
    A[kubectl apply / Helm / ArgoCD] -->|AdmissionReview| B[Kubernetes API Server]
    B -->|HTTPS POST /mutate| C[LLM Budget Enforcer Webhook]
    C -->|JSON Patch: add sidecar container| B
    B --> D[Pod starts with 2 containers]

    subgraph pod[Running Pod]
      direction LR
      APP[App Container<br>points at localhost:8080]
      PROXY[Proxy Sidecar<br>llm-budget-enforcer:8080]
      APP -->|LLM API call| PROXY
      PROXY -->|within budget| UPSTREAM[Upstream LLM API<br>Bedrock / OpenAI]
      PROXY -->|over budget| ERR[429 Too Many Requests]
    end

    D --> pod
```

For every request the proxy checks the budget **before** forwarding — blocking calls that would exceed the limit before they reach the upstream API.

```mermaid
sequenceDiagram
    participant App as App Container
    participant Proxy as Proxy Sidecar
    participant DDB as DynamoDB
    participant LLM as Upstream LLM

    App->>Proxy: POST /v1/chat/completions
    Proxy->>Proxy: Load local state (tokens_used)
    Proxy->>DDB: GetItem(team_id) → token_budget
    Proxy->>Proxy: Estimate prompt tokens (tiktoken)
    alt tokens_used + estimate > budget
        Proxy-->>App: 429 Too Many Requests
    else within budget
        Proxy->>LLM: Forward request
        LLM-->>Proxy: Response + usage stats
        Proxy->>Proxy: Count actual tokens from response
        Proxy->>Proxy: Update state file
        Proxy-->>App: Forward response
    end
```

Application containers point their LLM client at `http://localhost:8080` instead of the upstream API. The proxy forwards compliant requests transparently and returns `429 Too Many Requests` once a session's token budget is exhausted.

Pod creation is never blocked — the webhook uses `failurePolicy: Ignore`, so if the webhook is unavailable, pods start normally without the sidecar.

## Architecture

```mermaid
graph TB
    subgraph k8s[Kubernetes Cluster]
        MWC[MutatingWebhookConfiguration]
        WH[Webhook Server<br>FastAPI on :8443]
        NS[Labelled Namespace<br>llm-budget-enforcer/inject=enabled]
        POD[Pod<br>App + Proxy Sidecar]
    end

    subgraph aws[AWS Services]
        DDB[(DynamoDB<br>Budget Records)]
        SNS[SNS Topic<br>Budget Alerts]
        CW[CloudWatch<br>Metrics + Alarms]
        ECR[ECR<br>Container Images]
        EKS_PI[EKS Pod Identity<br>Short-lived credentials]
    end

    subgraph tf[Terraform]
        INFRA[IAM Role · DynamoDB<br>SNS · CloudWatch]
        EI[Pod Identity Association<br>SA → IAM Role]
    end

    NS -->|triggers injection| MWC
    MWC -->|intercepts pod CREATE| WH
    WH -->|inject sidecar spec| POD
    POD -->|budget check| DDB
    POD -->|breach alert| SNS
    POD -->|metrics| CW
    ECR -->|pull images| POD
    EKS_PI -->|AWS credentials| POD
    tf -->|provisions| aws
```

## Repository layout

```
bootstrap/        One-time Terraform config — creates S3 bucket + DynamoDB table for remote state
test-infra/       Minimal EKS cluster for local testing (not required for production)
test-pods/        E2E injection tests — Terraform IAM, Kubernetes Job, Python test client (Bedrock)
  client/         Test client image — phases: direct Bedrock, proxy call, budget exhaustion
  k8s/            Kubernetes manifests for the test Job
  terraform/      Pod Identity Association binding test SA to the enforcer IAM role
proxy/            FastAPI sidecar — token counting, budget enforcement, state I/O
webhook/          Mutating admission webhook — injects proxy sidecar into pods at admission time
k8s/              Kubernetes manifests — MutatingWebhookConfiguration, RBAC, Service, Deployments
terraform/        AWS infrastructure — DynamoDB (budgets), SNS (alerts), CloudWatch, IAM/Pod Identity
scripts/          provision.py, destroy.py, deploy.py, docker_build.py, ecr_setup.py, gen_webhook_cert.py
```

## Prerequisites

- AWS account + credentials configured locally (`aws configure` or `AWS_PROFILE`)
- Terraform >= 1.9 (`brew install terraform` / `choco install terraform`)
- `tflint` (`brew install tflint` / `choco install tflint`)
- `kubectl`
- Docker
- [uv](https://docs.astral.sh/uv/) (`curl -LsSf https://astral.sh/uv/install.sh | sh`)

---

## Setup

### Prerequisites

Fill in the `terraform.tfvars` files before running anything:

```bash
cp test-infra/terraform.tfvars.example test-infra/terraform.tfvars   # edit if needed
cp terraform/terraform.tfvars.example  terraform/terraform.tfvars    # fill in your values
```

### Provision everything

```bash
uv run scripts/provision.py
```

This runs all steps in order:

| Step | What it does |
|---|---|
| 1 | Bootstrap Terraform remote state (S3 + DynamoDB lock) |
| 2 | Spin up EKS test cluster (`test-infra/`) — ~15 min |
| 3 | Provision AWS infrastructure: DynamoDB, SNS, CloudWatch, IAM |
| 4 | Create ECR repos + Docker login |
| 5 | Build and push `llm-budget-enforcer-proxy` and `llm-budget-enforcer-webhook` |
| 6 | Deploy to Kubernetes + generate TLS cert for the webhook |
| 7 | E2E test setup: Pod Identity, test budget record, test-client image, test Job |

**Flags** to skip steps you've already completed:

```bash
uv run scripts/provision.py --skip-bootstrap   # remote state bucket already exists
uv run scripts/provision.py --skip-cluster     # EKS cluster already running
uv run scripts/provision.py --skip-build       # images already in ECR
uv run scripts/provision.py --skip-e2e         # skip E2E test setup (Step 7)
```

### Tear down

```bash
uv run scripts/destroy.py        # removes k8s resources + AWS infra, keeps EKS cluster
uv run scripts/destroy.py --all  # full teardown including EKS cluster
```

---

## After setup

### Enable injection on a namespace

```bash
kubectl label namespace my-namespace llm-budget-enforcer/inject=enabled
```

Any new pod in that namespace will have the proxy sidecar injected automatically.

---

### Configure team budgets

Write budget records to DynamoDB for each team or session you want to cap:

```bash
aws dynamodb put-item \
  --table-name llm-budget-enforcer-ai-cost-budgets \
  --item '{
    "team_id":      {"S": "my-team"},
    "token_budget": {"N": "100000"},
    "alert_at_pct": {"N": "80"}
  }'
```

Or use the `team_budgets` Terraform variable to manage budgets as code:

```hcl
# terraform/terraform.tfvars
team_budgets = {
  my-team = { token_budget = 100000, alert_at_pct = 80 }
  staging = { token_budget = 500000, alert_at_pct = 90 }
}
```

---

### Run end-to-end injection tests

The E2E test validates the full pipeline: namespace label → webhook injects sidecar → sidecar proxies to Bedrock → budget exhausted → 429 returned. **Cost: < $0.01 per run.**

```bash
# Delete any previous run (Jobs are immutable)
kubectl delete job bedrock-proxy-e2e -n llm-budget-enforcer-test --ignore-not-found

# Re-deploy test manifests and run
REGISTRY=<account>.dkr.ecr.us-east-1.amazonaws.com uv run scripts/deploy.py --test-pods

kubectl wait --for=condition=complete job/bedrock-proxy-e2e \
  -n llm-budget-enforcer-test --timeout=300s

kubectl logs job/bedrock-proxy-e2e -n llm-budget-enforcer-test -c test-client
```

Expected output:
```
[a] PASS — Bedrock responded: 'OK'
[b] PASS — proxy responded: 'OK'
[c] PASS — 429 received on attempt 25

All phases PASSED.
```

Inspect proxy state after the run:
```bash
POD=$(kubectl get pod -n llm-budget-enforcer-test -l app=e2e-test -o name | head -1)
kubectl exec -n llm-budget-enforcer-test $POD -c llm-budget-enforcer-proxy -- cat /var/enforcer/state.json
```

Expected: `{"tokens_used": <N>, "status": "terminated", "calls": <N>}`

---

### Point your LLM client at the proxy

```python
import openai
client = openai.OpenAI(base_url="http://localhost:8080/v1")
```

No other changes to application code are required. Once the session's token budget is exhausted, the proxy returns `429 Too Many Requests`.

---

## Running locally (without Kubernetes)

The proxy can be run standalone for development and manual testing. AWS calls (DynamoDB, SNS) can use real credentials or be skipped entirely — if no budget record is found, the proxy defaults to allow.

```bash
# Install dependencies
uv sync

# Configure
export ENFORCER_UPSTREAM_URL=https://api.openai.com
export ENFORCER_DYNAMODB_TABLE=llm-budget-enforcer-ai-cost-budgets
export ENFORCER_SNS_TOPIC_ARN=arn:aws:sns:ap-southeast-2:<account>:llm-budget-enforcer-budget-alerts
export ENFORCER_STATE_PATH=/tmp/enforcer-state.json

# Start
uv run uvicorn proxy.main:app --reload --port 8080

# Test
curl http://localhost:8080/v1/chat/completions \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer $OPENAI_API_KEY" \
  -d '{"model": "gpt-4o-mini", "messages": [{"role": "user", "content": "hello"}]}'
```

---

## Development

```bash
uv run scripts/test.py                                             # full suite
uv run scripts/test.py proxy/tests/test_budget.py::test_limit_enforced  # single test
uv run scripts/lint.py                                             # ruff + mypy
uv run scripts/fmt.py                                              # ruff format
```

AWS calls in tests are mocked with [moto](https://github.com/getmoto/moto) — no live AWS account needed for the test suite.

---

## Configuration

### Proxy sidecar (`proxy/`)

| Variable | Description |
|---|---|
| `BUDGET_TABLE` | DynamoDB table name for budget records |
| `SNS_TOPIC_ARN` | SNS topic ARN for budget alerts |
| `TEAM_ID` | Team identifier — injected by the webhook from pod labels/annotations |
| `ENFORCER_STATE_PATH` | State file path (default: `/var/enforcer/state.json`) |

### Webhook (`webhook/`)

| Variable | Description |
|---|---|
| `SIDECAR_IMAGE` | Full image URI of the proxy sidecar to inject |
| `ENFORCER_DYNAMODB_TABLE` | Passed through to the injected sidecar as `BUDGET_TABLE` |
| `ENFORCER_SNS_TOPIC_ARN` | Passed through to the injected sidecar as `SNS_TOPIC_ARN` |
| `ENFORCER_STATE_PATH` | Passed through to the injected sidecar (default: `/var/enforcer/state.json`) |
| `WEBHOOK_TLS_CERT_FILE` | Path to TLS certificate (default in deployment: `/tls/tls.crt`) |
| `WEBHOOK_TLS_KEY_FILE` | Path to TLS private key (default in deployment: `/tls/tls.key`) |

### Team ID resolution

The webhook sets `TEAM_ID` on the injected sidecar using this priority order:
1. Pod annotation `llm-budget-enforcer/team-id`
2. Pod label `app`
3. Pod `generateName` (prefix before the trailing `-`)

---

## Roadmap

- [x] Proxy implementation — token counting, budget check, 429 enforcement
- [x] Mutating webhook — sidecar injection
- [x] Kubernetes manifests — webhook deployment, RBAC, TLS
- [x] AWS Bedrock support (InvokeModel + Converse APIs, cross-region inference profiles)
- [ ] Streaming response support (chunked token counting)
- [ ] Multi-provider support (OpenAI, Azure OpenAI)
- [ ] Soft budget warnings before hard cutoff (configurable threshold)
- [ ] Per-model pricing table for cost tracking alongside token counts
- [ ] Helm chart for easier deployment
- [ ] Grafana dashboard for CloudWatch metrics

---

## Contributing

Issues and PRs welcome. If you're using this in production or have a use case that isn't covered, open an issue — it helps prioritise the roadmap.

## License

MIT
