FROM python:3.13-slim-bookworm AS builder

COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

COPY main.py ./
RUN uv sync --frozen --no-dev


FROM python:3.13-slim-bookworm

RUN useradd -m testclient

WORKDIR /app
COPY --from=builder /app /app

USER testclient

CMD ["/app/.venv/bin/python", "main.py"]
