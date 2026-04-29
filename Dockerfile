FROM python:3.13-slim-bookworm AS builder

COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

COPY proxy/ ./proxy/
RUN uv sync --frozen --no-dev


FROM python:3.13-slim-bookworm

RUN useradd -m sidecar && mkdir -p /var/enforcer && chown sidecar:sidecar /var/enforcer

WORKDIR /app
COPY --from=builder /app /app

USER sidecar

EXPOSE 8080
CMD ["/app/.venv/bin/uvicorn", "proxy.main:app", "--host", "0.0.0.0", "--port", "8080"]