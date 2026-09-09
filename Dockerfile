# syntax=docker/dockerfile:1
FROM python:3.13-slim

COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy

WORKDIR /app

# Dependencies first so edits to source do not invalidate the layer.
# --frozen installs exactly what uv.lock pins, which is what makes a build on
# the judges' machine identical to a build on ours.
# Set --build-arg INSTALL_DEV=true to get an image that can run the test suite.
# The default image stays lean and has no test dependencies in it.
ARG INSTALL_DEV=false

COPY pyproject.toml uv.lock README.md ./
COPY src ./src
RUN if [ "$INSTALL_DEV" = "true" ]; then uv sync --frozen; else uv sync --frozen --no-dev; fi

COPY tests ./tests
COPY architecture ./architecture

ENV PATH="/app/.venv/bin:$PATH" \
    CHECKPOINT_DB=/app/data/checkpoints.sqlite

# The checkpoint database lives on a writable volume so a suspended approval
# survives a container restart.
RUN mkdir -p /app/data && \
    useradd --create-home --uid 1000 agent && \
    chown -R agent:agent /app
USER agent

EXPOSE 8000

HEALTHCHECK --interval=15s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4).status==200 else 1)"

CMD ["uvicorn", "hackathon_agent.main:app", "--host", "0.0.0.0", "--port", "8000"]
