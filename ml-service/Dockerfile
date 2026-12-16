# ResearchOS ml-service image (fastembed on ONNX Runtime, CPU only). Build context: ml-service/.
FROM python:3.15-slim@sha256:b70a7fb3e60ceaf202ec9643be7d05cfddd334840ec58c54cda64242d743e41d AS build
RUN pip install --no-cache-dir uv==0.13.0
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PROJECT_ENVIRONMENT=/opt/venv
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project
COPY app ./app

# Runtime image (default target): no uv, no dev dependencies, non-root.
FROM python:3.15-slim@sha256:b70a7fb3e60ceaf202ec9643be7d05cfddd334840ec58c54cda64242d743e41d AS runtime
# /models is created owned by the app user so a fresh named volume mounted there (hf-cache)
# inherits that ownership and models-init can write it; ml-service mounts it read-only.
# The home directory must be writable: huggingface_hub keeps its download (xet) cache there.
RUN useradd --system --uid 10001 --create-home --home-dir /home/app app \
    && mkdir /models && chown app:app /models
WORKDIR /app
COPY --from=build /opt/venv /opt/venv
COPY --from=build /app/app /app/app
ENV PATH=/opt/venv/bin:$PATH PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 \
    OMP_NUM_THREADS=2 MODEL_CACHE_DIR=/models HF_HUB_DISABLE_TELEMETRY=1
USER app
EXPOSE 8100
CMD ["uvicorn", "app.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8100"]
