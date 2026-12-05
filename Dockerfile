# VoiceGuard - single image: builds the React dashboard, serves it + the API from FastAPI.
#   docker build -t voiceguard . && docker run --rm -p 8000:8000 voiceguard
# Base images are pinned by tag AND digest.

# ---------- 1. frontend build ----------
FROM node:20.18.1-alpine3.20@sha256:9b5af1cc895fe7231c351cc1ea653322742091fb5d1ea8f1eb404c11e2b4da56 AS frontend
WORKDIR /fe
COPY src/frontend/package.json src/frontend/package-lock.json src/frontend/.npmrc ./
RUN npm ci --no-audit --no-fund
COPY src/frontend/ ./
RUN npm run build

# ---------- 2. python runtime base ----------
FROM python:3.12.8-slim-bookworm@sha256:2199a62885a12290dc9c5be3ca0681d367576ab7bf037da120e564723292a2f0 AS base
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONPATH=/app/src
WORKDIR /app
COPY requirements.txt ./
# --no-deps + pip check: install exactly the pinned set and fail if it is not self-consistent.
RUN pip install --no-deps -r requirements.txt && pip check
COPY policies/ policies/
COPY data/sample/ data/sample/
COPY src/voiceguard/ src/voiceguard/
COPY --from=frontend /fe/dist/ src/frontend/dist/
RUN useradd --uid 10001 --create-home vg && mkdir -p var && chown vg var
EXPOSE 8000

# ---------- 3. test image (make test) ----------
FROM base AS test
COPY requirements-dev.txt ./
RUN pip install --no-deps -r requirements-dev.txt && pip check
COPY pyproject.toml ./
COPY tests/ tests/
COPY scripts/ scripts/
COPY load_tests/locustfile.py load_tests/locustfile.py
COPY data/ data/
USER vg
CMD ["python", "-m", "pytest", "-q"]

# ---------- 4. runtime (default target) ----------
FROM base AS runtime
# 4 uvicorn processes, each with its own in-process worker pool (measured: ~2x the single-process
# throughput, see README Performance). Safe on one SQLite file: schema init, policy bootstrap and
# seeding are serialised/idempotent, queue claims are atomic. Override with -e WEB_CONCURRENCY=1.
ENV WEB_CONCURRENCY=4
USER vg
HEALTHCHECK --interval=10s --timeout=3s --start-period=10s --retries=3 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/v1/health',timeout=2).status==200 else 1)"
CMD ["uvicorn", "voiceguard.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
