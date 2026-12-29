# Development image for the backend, running on Linux inside Docker.
#
# Why this exists: Windows Smart App Control refuses unsigned compiled Python packages (it blocked
# `uuid_utils`, see docs/HANDOFF.md). Smart App Control does not apply inside a Linux container, so
# the backend and its tests run here with Windows protection left ON. It also matches how the
# backend will be deployed later (Phase 10).
#
# The source code is NOT copied into the image: docker-compose.yml mounts ./backend at /app, so
# edits on Windows show up at once and the server reloads. The Python packages live in /opt/venv,
# outside the mounted folder, so the Windows `.venv` is never used.

# Two images from one file: `development` (what docker-compose.yml builds: source mounted, auto-reload) and `production`
# (the code is INSIDE the image, no reload, a non-root user). Build the production one with:
#   docker build --target production -t chatbot-backend ./backend

FROM python:3.12-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    UV_LINK_MODE=copy \
    UV_HTTP_TIMEOUT=300 \
    PATH="/opt/venv/bin:$PATH"

# Same uv version as on the development PC (docs/TECH_STACK.md).
RUN pip install --no-cache-dir uv==0.12.24

WORKDIR /app

# Install exactly the versions pinned in uv.lock (hashes are checked). Only the two dependency
# files are copied, so this slow step is cached until they change.
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-install-project


# ---------------------------------------------------------------------------------------------------------------------
# Development: the source is mounted at /app by docker-compose.yml.
FROM base AS development

EXPOSE 8000

# 0.0.0.0 so the port mapping can reach it (docker-compose.yml publishes it on 127.0.0.1 only).
# --reload-dir app: watch our code, not the whole mounted folder.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--reload", "--reload-dir", "app"]

# ---------------------------------------------------------------------------------------------------------------------
# Production: nothing is mounted. Only what the running service and its migrations need is copied in (no tests, no evals, no
# uploads, no .env files: `.dockerignore` keeps them out of the build context too). It runs as an ordinary user, never root.
# Settings and secrets come ONLY from environment variables set by the hosting platform; the start-up gate
# (app/startup_checks.py) refuses to start if they are unsafe.
FROM base AS production

# Test and development tools are not needed to run the service: take them out of the image.
RUN uv sync --frozen --no-dev --no-install-project

RUN useradd --system --uid 10001 --no-create-home --shell /usr/sbin/nologin app \
    && mkdir -p /app/uploads/knowledge \
    && chown -R app:app /app/uploads

COPY --chown=root:root pyproject.toml alembic.ini ./
COPY --chown=root:root app ./app
COPY --chown=root:root migrations ./migrations
COPY --chown=root:root scripts ./scripts

USER app
ENV ENVIRONMENT=production \
    LOG_FORMAT=json \
    WEB_CONCURRENCY=2

EXPOSE 8000

# The platform's proxy (not this process) is the public door and ends HTTPS. No access log: the application writes its own
# one-line request log (route template, status, time, request id) and the uvicorn one would include query strings.
# `python -c` rather than curl: the slim image has no curl.
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD ["python", "-c", "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4).status == 200 else 1)"]

CMD ["python", "-m", "app.serve"]
