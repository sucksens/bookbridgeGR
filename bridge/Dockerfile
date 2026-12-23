# Puente bookbridgeGR — solo biblioteca estándar de Python 3.13.
FROM python:3.13-alpine

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    BRIDGE_DATA_DIR=/data \
    BRIDGE_PORT=8080

WORKDIR /app
COPY *.py /app/bridge/

EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=5s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/healthz')" || exit 1

CMD ["python", "-m", "bridge"]
