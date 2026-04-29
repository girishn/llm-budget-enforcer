FROM python:3.13-slim-bookworm AS builder

COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

COPY webhook/ ./webhook/
RUN uv sync --frozen --no-dev


FROM python:3.13-slim-bookworm

RUN useradd -m webhook

WORKDIR /app
COPY --from=builder /app /app

USER webhook

EXPOSE 8443
CMD ["/app/.venv/bin/uvicorn", "webhook.main:app", \
     "--host", "0.0.0.0", "--port", "8443", \
     "--ssl-certfile", "/tls/tls.crt", \
     "--ssl-keyfile", "/tls/tls.key"]
