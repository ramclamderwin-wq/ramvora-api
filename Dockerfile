FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    OMP_THREAD_LIMIT=1 \
    MALLOC_ARENA_MAX=2 \
    PIP_NO_CACHE_DIR=1

RUN apt-get update \
    && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-eng tesseract-ocr-spa tesseract-ocr-osd gosu \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY scripts/copy_pdfium_licenses.py /tmp/copy_pdfium_licenses.py
RUN python /tmp/copy_pdfium_licenses.py && rm /tmp/copy_pdfium_licenses.py

COPY app ./app
# Build identifier for /health (Render passes RENDER_GIT_COMMIT as a build argument).
ARG RENDER_GIT_COMMIT=""
RUN printf '{"commit": "%s", "built_at": "%s"}\n' "$RENDER_GIT_COMMIT" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" > /app/BUILD_INFO.json
COPY THIRD_PARTY_NOTICES.md .
COPY docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh
RUN useradd --create-home --uid 10001 appuser \
    && mkdir -p /var/data \
    && chown -R appuser:appuser /app \
    && chmod 755 /usr/local/bin/docker-entrypoint.sh
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3)" || exit 1
ENTRYPOINT ["/usr/local/bin/docker-entrypoint.sh"]
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*"]
