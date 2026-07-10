#!/usr/bin/env bash
# 服务器部署：登录 ACR → pull 镜像 → 启动容器
set -euo pipefail

DEPLOY_DIR="${DEPLOY_DIR:-$(cd "$(dirname "$0")" && pwd)}"
cd "$DEPLOY_DIR"

COMPOSE="${COMPOSE:-docker compose}"
APP_PORT="${APP_PORT:-8000}"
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

echo "==> Pulling image and starting containers"
export IMAGE_TAG
$COMPOSE pull app
$COMPOSE up -d --remove-orphans

echo "==> Waiting for health check on port ${APP_PORT}"
for _ in $(seq 1 30); do
  if curl -fsS "http://127.0.0.1:${APP_PORT}/health" >/dev/null 2>&1; then
    echo "==> Health check passed"
    $COMPOSE ps
    echo "==> Deploy finished at $(date -Iseconds)"
    exit 0
  fi
  sleep 2
done

echo "ERROR: health check failed after 60s" >&2
$COMPOSE ps
$COMPOSE logs --tail=80
exit 1
