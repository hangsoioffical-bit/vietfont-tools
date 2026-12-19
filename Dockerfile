# VietFont Shield: self-hosted server. Build from the repository root: docker compose up -d --build
FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONUTF8=1 PLAYWRIGHT_BROWSERS_PATH=/ms-playwright \
    SHIELD_BIND=0.0.0.0 SHIELD_PORT=8766 SHIELD_DATA=/data \
    OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
WORKDIR /app
COPY requirements.txt .
RUN apt-get update && apt-get install -y --no-install-recommends libatomic1 sqlite3 \
 && pip install --no-cache-dir -r requirements.txt \
 && playwright install --with-deps chromium-headless-shell \
 && rm -rf /var/lib/apt/lists/* /root/.cache
COPY shield/ /app/shield/
COPY font_safety.py license_core.py /app/
COPY web/ /app/web/
COPY fonts/ /seed-fonts/
RUN useradd -r -u 10001 -d /app shield && mkdir -p /data && chown shield /data && chmod -R a+rX /ms-playwright
USER shield
EXPOSE 8766
HEALTHCHECK --interval=60s --timeout=5s --start-period=60s \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8766/healthz', timeout=4)" || exit 1
# the seed fonts are (re)installed into the data volume on every start (idempotent), then the server runs
CMD ["sh", "-c", "python -X utf8 -m shield.app.setup_preview --fonts /seed-fonts --fonts-only && exec python -X utf8 -m shield.app"]
