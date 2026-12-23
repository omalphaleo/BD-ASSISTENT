# Backend image: used for BOTH the API and the worker (different start command, see
# docker-compose.yml). Build context is BD_BACKEND/. No secrets here: configuration
# arrives as environment variables at run time.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

# Install dev tools (pytest, ruff) too. Local compose sets true; production builds leave it false.
ARG INSTALL_DEV=false

WORKDIR /srv

RUN useradd --create-home --uid 10001 appuser

# Upload directory for import files (M2-A1). It must exist and belong to appuser before the
# compose `uploads` volume is mounted on it: a new named volume copies this ownership, so the
# non-root api and worker processes can both write and read it. Matches UPLOAD_DIR's default.
RUN mkdir -p /srv/uploads && chown appuser:appuser /srv/uploads
# The AI email generation log (app/core/ai_email_logger.py): /srv is root-owned, so the
# non-root worker could not create this directory itself.
RUN mkdir -p /srv/logs && chown appuser:appuser /srv/logs

# Local embedding model (T-605). Settings first: the model name is pinned HERE, once; the download
# below and the running app both read it (the app's own default in config.py only serves runs
# outside Docker). The files live in /srv/models, baked into the image, so a running container
# never downloads anything: EMBEDDING_LOCAL_FILES_ONLY makes the app refuse to.
ENV EMBEDDING_MODEL_NAME=BAAI/bge-base-en-v1.5 \
    EMBEDDING_CACHE_DIR=/srv/models \
    EMBEDDING_LOCAL_FILES_ONLY=true

# Early layer: only pyproject.toml is copied, so a normal code change does not re-run this step and
# the model is not downloaded again. The fastembed version is read from pyproject.toml (its one
# home), never repeated here. Needs internet access to Hugging Face; a failed download fails the
# build. Ownership is set in this layer so the final chown does not copy the model files again.
COPY pyproject.toml ./pyproject.toml
RUN pip install "$(python -c "import tomllib; print(next(d for d in tomllib.load(open('pyproject.toml', 'rb'))['project']['dependencies'] if d.startswith('fastembed')))")" \
    && mkdir -p "$EMBEDDING_CACHE_DIR" \
    && python -c "import os; from fastembed import TextEmbedding; TextEmbedding(model_name=os.environ['EMBEDDING_MODEL_NAME'], cache_dir=os.environ['EMBEDDING_CACHE_DIR'])" \
    && chown -R appuser:appuser /srv/models

COPY . .
# Late layer: install the app, then prove the baked-in files work offline with the app's own code
# (loads the model, embeds one text, checks 768 numbers); the build fails if not. The chown skips
# /srv/models, which already belongs to appuser.
RUN if [ "$INSTALL_DEV" = "true" ]; then pip install -e ".[dev]"; else pip install -e .; fi \
    && python -m app.ai.local_embeddings \
    && find /srv -mindepth 1 -path /srv/models -prune -o -exec chown appuser:appuser {} +

USER appuser
EXPOSE 8000

# Default: API. The worker service overrides this command.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
