FROM ghcr.io/astral-sh/uv:python3.13-trixie-slim AS base
# Outside of /app, since compose.yaml mounts this directory there
ENV UV_PROJECT_ENVIRONMENT=/venv UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
ENV PATH="/venv/bin:$PATH" PYTHONUNBUFFERED=1
WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
COPY hunt_scraper hunt_scraper

# For tests and compose.yaml. Runs the code in /app.
FROM base AS dev
COPY tests tests
RUN uv sync --frozen
CMD ["pytest"]

FROM base AS build
RUN uv sync --frozen --no-dev --no-editable

FROM ghcr.io/astral-sh/uv:python3.13-trixie-slim
COPY --from=build /venv /venv
ENV PATH="/venv/bin:$PATH" PYTHONUNBUFFERED=1
# Where to put an .env, if you need one. Everything else is kept in Jolly Roger.
WORKDIR /data
VOLUME /data
CMD ["hunt-scraper"]
