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

FROM python:3.12-slim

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

EXPOSE 8000

# 0.0.0.0 so the port mapping can reach it (docker-compose.yml publishes it on 127.0.0.1 only).
# --reload-dir app: watch our code, not the whole mounted folder.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--reload", "--reload-dir", "app"]
