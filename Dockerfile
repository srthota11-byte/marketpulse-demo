# syntax=docker/dockerfile:1
FROM node:26.13.1-bookworm-slim@sha256:0042e17d232a87a2cd485be1da7900fca4d10a4ad11b29e9285da1d2e54798c9 AS frontend
WORKDIR /build
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --ignore-scripts --no-audit
COPY frontend/ ./
RUN npm run build

FROM ghcr.io/astral-sh/uv:0.13.10@sha256:a3ea1357342c1a4bf9a0c53a3deb1b55379aefa037338d8113d5771efa01774f AS uv
FROM python:3.12.16-slim-bookworm@sha256:632b142d1919e68b62ff253ce73cec78dc0ea7ae7809f096f50e36311ac3d0b2 AS app
ARG WITH_RANKING=1
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 UV_NO_ENV_FILE=1 UV_PYTHON_DOWNLOADS=never UV_LINK_MODE=copy
WORKDIR /app
COPY --from=uv /uv /usr/local/bin/uv
# ps supports worker RSS sampling. libgomp is the Linux LightGBM OpenMP runtime.
RUN apt-get update && apt-get install -y --no-install-recommends procps libgomp1 \
    && rm -rf /var/lib/apt/lists/* \
    && mkdir -m 700 /demo && chown 10001:10001 /demo
COPY pyproject.toml uv.lock ./
COPY src/ ./src/
RUN if [ "$WITH_RANKING" = "1" ]; then \
      uv sync --locked --no-dev --extra ranking; \
    elif [ "$WITH_RANKING" = "0" ]; then uv sync --locked --no-dev; \
    else exit 2; fi
COPY --from=frontend /build/dist ./frontend/dist
COPY scripts/container_demo.py ./scripts/container_demo.py
USER 10001:10001
EXPOSE 8765
ENTRYPOINT ["/app/.venv/bin/python", "/app/scripts/container_demo.py"]
