# ResearchOS API / worker image. Build context: repository root.
# Base: Pango, HarfBuzz and DejaVu fonts for WeasyPrint (PDF report downloads). DejaVu covers ₹ and
# accented Latin; no font is fetched at render time.
FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016 AS base
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
       libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz-subset0 fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*

FROM base AS build
RUN pip install --no-cache-dir uv==0.13.0
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PROJECT_ENVIRONMENT=/opt/venv
WORKDIR /app
COPY backend/pyproject.toml backend/uv.lock ./
RUN uv sync --locked --no-dev --no-install-project
COPY backend/app ./app
COPY backend/migrations ./migrations
COPY backend/alembic.ini ./

# Test image: dev dependencies + tests, used by `make integration` inside the Compose network.
FROM build AS test
RUN uv sync --locked --no-install-project
COPY backend/tests ./tests
COPY config /app/config
ENV PATH=/opt/venv/bin:$PATH
CMD ["pytest", "tests/integration", "-m", "integration", "-q"]

# Runtime image (default target): no dev dependencies, non-root.
FROM base AS runtime
RUN useradd --system --uid 10001 --home-dir /app app \
    && mkdir -p /data/exports && chown app /data/exports
WORKDIR /app
COPY --from=build /opt/venv /opt/venv
COPY --from=build /app /app
COPY config /app/config
ENV PATH=/opt/venv/bin:$PATH PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
USER app
EXPOSE 8000
CMD ["uvicorn", "app.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]
