FROM node:22-bookworm-slim AS web
WORKDIR /src
COPY package*.json ./
RUN npm ci --no-audit --no-fund
COPY frontend frontend
COPY vite.config.js tsconfig.json ./
RUN npm run build

FROM python:3.13-slim
WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt && useradd --create-home --uid 10001 sroki
COPY --chmod=0644 deadline_extractor.py ./
COPY server server
COPY fixtures fixtures
COPY --from=web /src/dist dist
USER sroki
EXPOSE 8017
CMD ["python","-m","uvicorn","server.app:app","--host","0.0.0.0","--port","8017","--no-access-log"]
