# Cloud Run image: one service serves the API, WebSockets and the web app.
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PORT=8080
WORKDIR /app

COPY backend/pyproject.toml backend/
COPY backend/sahayak backend/sahayak
RUN pip install "./backend[firestore]"

COPY web web
COPY evals/results evals/results
COPY evals/*.jsonl evals/

ENV WEB_DIR=/app/web EVALS_DIR=/app/evals
CMD ["sh", "-c", "uvicorn sahayak.main:app --app-dir /app/backend --host 0.0.0.0 --port ${PORT} --ws-ping-interval 20"]
