FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1

WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY thread_helper ./thread_helper
RUN pip install . \
 && useradd --system --uid 10001 --home /app helper \
 && mkdir -p /data /secrets \
 && chown helper:helper /data /secrets \
 && chmod 700 /secrets

USER helper
EXPOSE 2290
HEALTHCHECK --interval=60s --timeout=5s --start-period=20s \
  CMD python -c "import urllib.request,os; urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\",\"2290\")}/api/health', timeout=4)"
CMD ["thread-helper"]
