> Status banner: Operational deployment runbook. Canonical artifacts win on conflict; read `spec/README.md`, `spec/intent.md`, `spec/architecture.md`, `spec/l1-scope.md`, `spec/api/telegram-interface.yaml`, `spec/schemas/`, and `spec/errors/errors.yaml` first.

# Runbook: Deploy to a server (Docker) + first start

This runbook deploys the Telegram bot as a single Docker container using Docker Compose.

## 0) Prerequisites

- A Linux server with outbound HTTPS access (TCP/443) to:
  - `api.telegram.org`
  - `api.voidai.app`
- Docker Engine + Docker Compose plugin installed (`docker compose version` works).
- A Telegram bot token (`BOT_TOKEN`) and VoidAI API key (`VOIDAI_API_KEY`).

## 1) Create a deploy directory

```bash
mkdir -p /opt/ai-chating-bot
cd /opt/ai-chating-bot
```

## 2) Put the project on the server

Option A (recommended): clone the repo (or copy it over) into `/opt/ai-chating-bot`.

Make sure these files exist in the directory:

- `Dockerfile`
- `docker-compose.yml`
- `requirements.txt`
- `src/`

## 3) Create the runtime env file

Create `/opt/ai-chating-bot/.env` (do not commit it).

Minimum required:

```bash
BOT_TOKEN=123456:telegram_token_here
VOIDAI_API_KEY=voidai_key_here
```

Optional overrides:

```bash
VOIDAI_MODEL=gpt-4o-mini
COUNT_NEW_MSG=5
INACTIVE_TIME_SEC=30
```

Notes:

- `DATABASE_PATH` is set by `docker-compose.yml` to `/data/db.sqlite3`.
- If you set `DATABASE_PATH` in `.env`, it will override the Compose default.

## 4) Prepare persistent directories

```bash
mkdir -p /opt/ai-chating-bot/data
mkdir -p /opt/ai-chating-bot/logs
```

What they store:

- `data/` → SQLite database (`db.sqlite3`).
- `logs/` → runtime logs, prompt log, and chat history snapshots (e.g. `logs/chats_history/for_startup/*.jsonl`).

## 5) Build and start

```bash
cd /opt/ai-chating-bot
docker compose up -d --build
```

## 6) Verify

Check container status:

```bash
docker compose ps
```

Tail logs:

```bash
docker compose logs -f --tail=200 bot
```

Expected first-start behaviour:

- Creates/migrates SQLite tables automatically.
- Starts Telegram polling (no HTTP port is exposed).
