FROM python:3.13-alpine
WORKDIR /app
COPY app/ /app/
USER 1000:1000
ENV PORT=8104 PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
HEALTHCHECK --interval=60s --timeout=5s --start-period=15s CMD wget -qO- http://127.0.0.1:$PORT/api/health || exit 1
CMD ["python", "server.py"]
