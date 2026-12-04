FROM node:24-alpine AS web
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.13-slim
COPY --from=ghcr.io/astral-sh/uv:0.11 /uv /usr/local/bin/uv
# DejaVu gives PDF exports full Unicode coverage. The compiler is only for pure-Python source builds.
RUN apt-get update && apt-get install -y --no-install-recommends fonts-dejavu-core && rm -rf /var/lib/apt/lists/* \
 && useradd --uid 10001 --create-home app && mkdir -p /app /data && chown app /app /data
WORKDIR /app/backend
ENV UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never PYTHONUNBUFFERED=1 PATH=/app/backend/.venv/bin:$PATH
COPY backend/pyproject.toml backend/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY backend/ ./
COPY agent_configs/ /app/agent_configs/
COPY document_templates/ /app/document_templates/
COPY --from=web /web/dist /app/frontend/dist
ENV PYTHONPATH=/app/backend BIP_DATA_DIR=/data BIP_ENVIRONMENT=production
USER app
EXPOSE 8400
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8400"]
