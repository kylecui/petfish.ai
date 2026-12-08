# Linux verification sandbox for petfish.ai.
#
# We develop on Windows; this image pins Python 3.12, a POSIX shell and LF fixtures so a
# green pytest run here proves the installer and test suite work on Linux, not just on
# the developer box. The repo is bind-mounted at /work at runtime - nothing from the
# working tree is baked in. The build context is ONLY docker/verify (see
# docker-compose.yml), so the repo - with its Windows .venv - is never shipped as build
# context.
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTEST_ADDOPTS="-p no:cacheprovider"

RUN apt-get update \
    && apt-get install -y --no-install-recommends git ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# The repo is bind-mounted and owned by the host user; git refuses to operate on it as
# root inside the container ('dubious ownership') and rev-parse fails.
RUN git config --system --add safe.directory '*'

# uv from the official image (pinned), used only to install CI's dependency set.
COPY --from=ghcr.io/astral-sh/uv:0.8.22 /uv /uvx /bin/

# Match .github/workflows/ci.yml: pytest + jsonschema>=4.20.0. pytest is NOT declared in
# pyproject.toml, so the image installs it explicitly just like CI does.
RUN uv pip install --system --no-cache pytest "jsonschema>=4.20.0"

WORKDIR /work

# Default: the same suite CI runs. scripts/verify_container.py overrides this.
CMD ["python", "-m", "pytest", "tests/", "-q"]
