# Public demo image (deployed on Render, see render.yaml; runs on any container host): visitors bring their own
# Gemini key.
#   docker build -t einstein-chat .
#   docker run -p 7860:7860 einstein-chat      -> http://localhost:7860

# Stage 1: build the React frontend.
FROM node:22-slim AS frontend
WORKDIR /frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

# Stage 2: the FastAPI server, which also serves the built frontend.
FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:0.12.22 /uv /bin/uv
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 UV_SYSTEM_PYTHON=1 UV_NO_CACHE=1

# Run as an unprivileged user (uid 1000) that owns the app folder.
RUN useradd --create-home --uid 1000 app
WORKDIR /app
COPY requirements.lock ./
RUN uv pip install -r requirements.lock

COPY --chown=app:app server.py ./
COPY --chown=app:app src/ src/
COPY --chown=app:app data/index/ data/index/
COPY --chown=app:app LICENSE-MIT LICENSE-APACHE ./
COPY --chown=app:app data/LICENSE.md data/
COPY --chown=app:app --from=frontend /frontend/dist frontend/dist
RUN mkdir -p data/visitors && chown -R app:app /app
USER app

# Download the embedding model at build time, so the first visitor doesn't wait for it.
RUN python -c "from src.memory_store import embed; embed(['warm-up'])"

ENV PUBLIC_DEMO=1
EXPOSE 7860
# Hosts such as Render set PORT; 7860 otherwise.
CMD ["sh", "-c", "exec uvicorn server:app --host 0.0.0.0 --port ${PORT:-7860}"]
