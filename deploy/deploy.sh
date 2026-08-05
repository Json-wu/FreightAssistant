#!/usr/bin/env bash
# 服务器部署：登录 ACR → pull 镜像 → 启动 app + mcp 容器
set -euo pipefail

DEPLOY_DIR="${DEPLOY_DIR:-$(cd "$(dirname "$0")" && pwd)}"
cd "$DEPLOY_DIR"

COMPOSE="${COMPOSE:-docker compose}"
APP_PORT="${APP_PORT:-8000}"
MCP_PORT="${MCP_PORT:-8001}"
ACR_REGISTRY="${ACR_REGISTRY:-crpi-g5p50ww96ven4gi1.cn-shanghai.personal.cr.aliyuncs.com}"
IMAGE_TAG="${IMAGE_TAG:-latest}"

echo "==> Deploying from ${DEPLOY_DIR} (tag: ${IMAGE_TAG})"

if [[ ! -f .env ]]; then
  echo "ERROR: .env not found in ${DEPLOY_DIR}" >&2
  exit 1
fi

if [[ ! -f docker-compose.yml ]]; then
  echo "ERROR: docker-compose.yml not found in ${DEPLOY_DIR}" >&2
  exit 1
fi

mkdir -p data/chat_sessions

if [[ -n "${ACR_USERNAME:-}" && -n "${ACR_PASSWORD:-}" ]]; then
  echo "==> Logging in to ACR (${ACR_REGISTRY})"
  echo "${ACR_PASSWORD}" | docker login "${ACR_REGISTRY}" -u "${ACR_USERNAME}" --password-stdin
fi

echo "==> Pulling image and starting containers (app + mcp)"
export IMAGE_TAG
$COMPOSE pull
$COMPOSE up -d --remove-orphans

echo "==> Waiting for app health check on port ${APP_PORT}"
app_ok=0
for _ in $(seq 1 30); do
  if curl -fsS "http://127.0.0.1:${APP_PORT}/health" >/dev/null 2>&1; then
    app_ok=1
    break
  fi
  sleep 2
done

echo "==> Waiting for mcp health check on port ${MCP_PORT}"
mcp_ok=0
for _ in $(seq 1 30); do
  if curl -fsS "http://127.0.0.1:${MCP_PORT}/health" >/dev/null 2>&1; then
    mcp_ok=1
    break
  fi
  sleep 2
done

$COMPOSE ps

if [[ "${app_ok}" -eq 1 && "${mcp_ok}" -eq 1 ]]; then
  echo "==> Health checks passed (app:${APP_PORT} mcp:${MCP_PORT})"
  echo "==> Deploy finished at $(date -Iseconds)"
  exit 0
fi

echo "ERROR: health check failed (app_ok=${app_ok} mcp_ok=${mcp_ok})" >&2
$COMPOSE logs --tail=80
exit 1
