> Status banner: Operational deployment runbook. Canonical artifacts win on conflict; read `spec/README.md`, `spec/intent.md`, `spec/architecture.md`, `spec/l1-scope.md`, `spec/api/telegram-interface.yaml`, `spec/schemas/`, and `spec/errors/errors.yaml` first.
>
> Primary production handoff: `../../RUNBOOK.md`. It includes first deploy, production updates, backup, rollback, and debugging.

# Runbook: Deploy to a server (Docker) + first start

This runbook deploys the Telegram bot as a single Docker container using Docker Compose.

## 0) Prerequisites

- A Linux server with outbound HTTPS access (TCP/443) to:
  - `api.telegram.org`
  - `api.openai.com`
- Docker Engine + Docker Compose plugin installed (`docker compose version` works).
- A Telegram bot token (`BOT_TOKEN`) and OpenAI API key (`OPENAI_API_KEY`).

## 1) Create a deploy directory

```bash
sudo id aibottg || sudo useradd --create-home --shell /bin/bash aibottg
mkdir -p /opt/ai-chating-bot
sudo chown aibottg:aibottg /opt/ai-chating-bot
sudo -iu aibottg
cd /opt/ai-chating-bot
```

Production host deploy user: `aibottg`.

Container runtime user from `Dockerfile`: `aibottg`.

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
OPENAI_API_KEY=openai_key_here
```

Optional overrides:

```bash
OPENAI_MODEL=gpt-6.2-sol
COUNT_NEW_MSG=5
INACTIVE_TIME_SEC=30
```

Notes:

- `DATABASE_PATH` is set by `docker-compose.yml` to `/data/db.sqlite3`.
- The Compose `environment` value has priority over `env_file`.

## 4) Prepare persistent storage

`docker-compose.yml` uses Docker named volumes by default:

- `bot_data` -> `/data` -> SQLite database (`db.sqlite3`).
- `bot_logs` -> `/app/logs` -> runtime logs, prompt log, and chat history snapshots.

Do not run `docker compose down -v` on production unless you intentionally want to delete persisted state.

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

## 7) Production updates

Use the primary runbook for subsequent updates:

```bash
cd /opt/ai-chating-bot
mkdir -p backups
docker compose stop bot
docker compose cp bot:/data/db.sqlite3 "./backups/db.sqlite3.$(date -u +%Y%m%dT%H%M%SZ)"
git pull --ff-only
docker compose config
docker compose up -d --build bot
docker compose logs -f --tail=200 bot
```

Full update, rollback, and debugging steps are maintained in `../../RUNBOOK.md`.
