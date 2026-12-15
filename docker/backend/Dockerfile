FROM python:3.11-slim

COPY --from=ghcr.io/astral-sh/uv:0.9.11 /uv /bin/uv

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/app/.venv \
    PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1

WORKDIR /app

# backend는 설치할 패키지가 아니라서(package = false) 의존성만 설치하면 끝이다
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    uv sync --frozen --no-dev --no-install-project

COPY manage.py ./
COPY config/ config/
COPY mart/ mart/
COPY pipeline/ pipeline/
COPY stations/ stations/

RUN useradd --create-home --uid 10001 app
USER app

EXPOSE 8000

# 로그는 표준 출력으로. 제어 소켓은 쓰지 않는다
ENTRYPOINT ["gunicorn", "config.wsgi:application"]
CMD ["--bind", "0.0.0.0:8000", "--workers", "2", "--access-logfile", "-", "--no-control-socket"]
