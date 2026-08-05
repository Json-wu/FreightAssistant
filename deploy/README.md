# Docker 部署（GitHub Actions 构建 → 阿里云 ACR → 服务器拉取启动）

## 架构

```
git push
  → GitHub Actions 构建镜像 → 推送 ACR
  → SCP 同步 deploy/ 配置（2 个文件）
  → SSH 执行 deploy.sh：docker pull + compose up
  → 宿主机 Nginx → 127.0.0.1:8000（自行配置）
```

服务器**不需要 git**，只需目录 `/root/workspace/git/freightassistant/` 下放配置文件 + `.env` + `data/`。

首次启动时，容器 entrypoint 会自动从镜像复制默认价目文件（`rates_config.json` 等）到 `./data/`（若尚不存在）。

## 服务器目录结构

```
/root/workspace/git/freightassistant/
├── docker-compose.yml    ← deploy/docker-compose.yml
├── deploy.sh             ← deploy/deploy.sh
├── .env                  ← 手动创建（参考仓库根目录 .env.example，生产设 DEBUG=false）
└── data/                 ← 持久化数据
```

---

## 一、服务器首次初始化

```bash
# 1. 安装 Docker
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker $USER
# 重新登录 SSH

# 2. 创建部署目录并复制配置文件
mkdir -p /root/workspace/git/freightassistant
cd /root/workspace/git/freightassistant

scp deploy/{docker-compose.yml,deploy.sh} user@服务器:/root/workspace/git/freightassistant/

# 3. 创建 .env
vim .env
chmod 600 .env
chmod +x deploy.sh
mkdir -p data/chat_sessions

# 4. 首次启动
docker login crpi-g5p50ww96ven4gi1.cn-shanghai.personal.cr.aliyuncs.com
./deploy.sh

curl http://127.0.0.1:8000/health
```

## 宿主机 Nginx 参考

```nginx
# 询价 Web / API
location /api/ {
    proxy_pass http://127.0.0.1:8000;
    proxy_read_timeout 600s;
    proxy_send_timeout 600s;
}

location / {
    proxy_pass http://127.0.0.1:8000;
}

# MCP（streamable-http）
location = /mcp-health {
    proxy_pass http://127.0.0.1:8001/health;
}

location /mcp {
    proxy_pass http://127.0.0.1:8001;
    proxy_http_version 1.1;
    proxy_set_header Host $host;
    proxy_set_header Authorization $http_authorization;
    proxy_buffering off;
    proxy_read_timeout 600s;
    proxy_send_timeout 600s;
}
```

生产 `.env` 务必设置 `MCP_AUTH_TOKEN`。Cursor 远程配置示例：

```json
{
  "mcpServers": {
    "freight-assistant": {
      "url": "https://你的域名/mcp",
      "headers": {
        "Authorization": "Bearer 与服务器 MCP_AUTH_TOKEN 相同"
      }
    }
  }
}
```

---

## 二、GitHub Secrets

| Secret | 说明 |
|--------|------|
| `ACR_USERNAME` | 阿里云 ACR 登录用户名 |
| `ACR_PASSWORD` | ACR 固定密码 |
| `SSH_HOST` / `SSH_USER` / `SSH_PRIVATE_KEY` | 服务器 SSH |
| `DEPLOY_PATH` | 部署目录，默认 `/root/workspace/git/freightassistant` |
| `OPENAI_API_KEY` | **发布前 Eval 必填**（意图提取） |
| `LANGSMITH_API_KEY` | **发布前 Eval 必填** |
| `OPENAI_BASE_URL` / `OPENAI_MODEL` | 可选，默认 OpenAI / gpt-4o-mini |
| `LANGSMITH_ENDPOINT` / `LANGSMITH_PROJECT` | 可选 |

---

## 三、自动部署（git push 后）

1. **LangSmith 意图+计费回归**（`regression-eval`）；失败则停止
2. 构建并推送镜像到 ACR
3. SCP 同步 `docker-compose.yml`、`deploy.sh`
4. SSH 执行 `./deploy.sh`

---

## 四、常用命令

```bash
cd /root/workspace/git/freightassistant

docker compose ps
docker compose logs -f app
curl http://127.0.0.1:8000/health

IMAGE_TAG=latest ./deploy.sh
IMAGE_TAG=<git-sha> ./deploy.sh   # 回滚
```

---

## 五、本地开发

仓库根目录使用 `docker-compose.yml`（本地 build）：

```bash
docker compose up -d --build
```

访问 http://localhost:8000/
