# Security evaluation runner (isolated researchos-sec project only). PyRIT is opt-in:
# SEC_WITH_PYRIT=1 adds about 1 GB of dependencies.
FROM python:3.15-slim@sha256:b70a7fb3e60ceaf202ec9643be7d05cfddd334840ec58c54cda64242d743e41d
RUN pip install --no-cache-dir uv==0.13.0
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH=/opt/venv/bin:$PATH PYTHONDONTWRITEBYTECODE=1
WORKDIR /suite
ARG SEC_WITH_PYRIT=0
COPY pyproject.toml uv.lock ./
RUN if [ "$SEC_WITH_PYRIT" = "1" ]; then uv sync --locked --no-dev --extra pyrit; \
    else uv sync --locked --no-dev; fi
COPY pyrit_suite ./pyrit_suite
COPY fixtures ./fixtures
COPY datasets/benign_controls.jsonl datasets/LICENSES.md ./datasets/
USER 65532
CMD ["python", "-m", "pyrit_suite.runner"]
