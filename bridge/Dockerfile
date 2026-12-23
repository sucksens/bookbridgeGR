# Puente bookbridgeGR — solo biblioteca estándar de Python 3.13.
FROM python:3.13-alpine

LABEL org.opencontainers.image.title="bookbridgeGR bridge" \
      org.opencontainers.image.description="Puente entre el plugin bookbridgeGR de KOReader y Grimmory 3.7.0 (API REST)" \
      org.opencontainers.image.licenses="AGPL-3.0-only"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    BRIDGE_DATA_DIR=/data \
    BRIDGE_PORT=8080 \
    LOG_LEVEL=INFO

WORKDIR /app
COPY *.py /app/bridge/

EXPOSE 8080
VOLUME ["/data"]
STOPSIGNAL SIGTERM

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import os, urllib.request; port = os.environ.get('BRIDGE_PORT', '8080'); urllib.request.urlopen(f'http://127.0.0.1:{port}/healthz', timeout=3)" || exit 1

CMD ["python", "-m", "bridge"]
