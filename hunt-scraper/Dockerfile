FROM python:3.13-slim AS base
RUN pip install --no-cache-dir --root-user-action=ignore uv
ENV UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
COPY hunt_scraper hunt_scraper

# CI runs this stage before publishing the next one
FROM base AS test
COPY tests tests
RUN uv sync --frozen
CMD ["uv", "run", "--frozen", "pytest"]

FROM base AS build
RUN uv sync --frozen --no-dev --no-editable

FROM python:3.13-slim
COPY --from=build /app/.venv /app/.venv
ENV PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1
# Holds .env and the undo history, so mount a directory here to keep them
WORKDIR /data
VOLUME /data
CMD ["hunt-scraper"]
