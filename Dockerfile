# python:3.14-slim, pinned to one build: an image is the same whenever it's
# rebuilt. Bump the digest (and requirements.lock) on purpose.
FROM python:3.14-slim@sha256:03d49e06b761277805c529646a538515c22d7b1e2240fc62b704b0e027a2ae2e

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1

WORKDIR /app
# Exact versions, checked by hash (pip-compile --generate-hashes).
COPY requirements.lock ./
RUN pip install --require-hashes -r requirements.lock
COPY pyproject.toml README.md LICENSE ./
COPY thread_helper ./thread_helper
RUN pip install --no-deps . \
 && useradd --system --uid 10001 --home /app helper \
 && mkdir -p /data /secrets \
 && chown helper:helper /data /secrets \
 && chmod 700 /secrets

USER helper
EXPOSE 2290
HEALTHCHECK --interval=60s --timeout=5s --start-period=20s \
  CMD python -c "import urllib.request,os; urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\",\"2290\")}/api/health', timeout=4)"
CMD ["thread-helper"]
