# Image for the API and the worker. Build from the repository root:
#   docker build -f backend/Dockerfile .
# The worker runs the TypeScript parser as a subprocess, so the image carries Node too.

FROM node:24-slim AS parser
WORKDIR /app/parser
COPY parser/package.json parser/package-lock.json ./
RUN npm ci --omit=dev --ignore-scripts
COPY parser/src ./src

FROM python:3.14-slim
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1
COPY --from=parser /usr/local/bin/node /usr/local/bin/node

WORKDIR /app/backend
COPY backend/requirements.lock ./
RUN pip install --no-cache-dir -r requirements.lock
COPY backend/ ./
ENV PYTHONPATH=/app/backend \
    CODEPILOT_PARSER_DIR=/app/parser \
    CODEPILOT_FIXTURES_DIR=/app/fixtures/repos

COPY --from=parser /app/parser /app/parser
COPY fixtures /app/fixtures

RUN useradd --system --uid 10001 --home-dir /app codepilot
USER codepilot
EXPOSE 8000
CMD ["uvicorn", "codepilot.api.app:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]
