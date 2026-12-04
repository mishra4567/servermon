FROM python:3.12-slim
WORKDIR /srv
COPY pyproject.toml .
COPY app app
COPY cli cli
RUN pip install --no-cache-dir .
# Runs as root so it can read other users' processes and all mounts (all mounts are read-only).
CMD ["sh", "-c", "uvicorn app.main:app --host ${SERVERMON_HOST:-127.0.0.1} --port ${SERVERMON_PORT:-8080}"]
