> Status banner: Operational update and debugging runbook. Canonical artifacts win on conflict; read `spec/README.md`, `spec/architecture.md`, `spec/l1-scope.md`, `spec/api/telegram-interface.yaml`, `spec/schemas/`, and `spec/errors/errors.yaml` first.
>
> Primary production handoff: `../../RUNBOOK.md`. It includes first deploy, production updates, backup, rollback, and debugging.

# Runbook: Updating and debugging (Docker)

## Updating the bot

From the deploy directory as production deploy user `aibottg` (example: `/opt/ai-chating-bot`):

1) Pull code updates (or copy the updated project files to the server):

```bash
sudo -iu aibottg
cd /opt/ai-chating-bot
git pull
```

2) Validate Compose and rebuild/restart:

```bash
docker compose config
docker compose up -d --build
```

3) Confirm it is running:

```bash
docker compose ps
docker compose logs -f --tail=200 bot
```

Notes:

- SQLite is persisted under Docker volume `bot_data` so upgrades keep state.
- Runtime logs and history snapshots are persisted under Docker volume `bot_logs`.
- DB migrations (adding missing columns, default backfills) run on startup in `src/database/database.py`.
- For production updates, stop the bot and copy `/data/db.sqlite3` to `./backups/` before rebuilding; see `../../RUNBOOK.md`.

## Debugging checklist

### 1) Container won’t start / restarts in a loop

```bash
docker compose ps
docker compose logs --tail=200 bot
```

Common causes:

- Missing `BOT_TOKEN` / `OPENAI_API_KEY` → startup raises in `src/config.py`.
- Bad `.env` formatting (spaces, quotes, wrong newline) → variables not loaded.
- Unexpected `DATABASE_PATH` change.

### 2) Telegram network errors (polling failures)

Symptoms in logs:

- timeouts
- cannot connect to `api.telegram.org:443`

Actions:

- Verify outbound connectivity and DNS from the server.
- Check proxy/firewall rules.
- If you run behind a corporate proxy, set system-wide proxy variables (and confirm `aiohttp` honours them).

### 3) OpenAI errors / empty model responses

Inspect bot logs and prompt log inside `/app/logs`:

- `/app/logs/bot.log`
- `/app/logs/final_prompt.md`

Actions:

- Verify `OPENAI_API_KEY` and `OPENAI_MODEL`.
- If you see non-200 responses from OpenAI, check the logged HTTP status and safe metadata.

### 4) Persistence issues (lost context after restart)

Expected persisted snapshot location:

- `/app/logs/chats_history/for_startup/*.jsonl` inside the container.

Actions:

- Ensure Docker volume `bot_logs` is mounted to `/app/logs`.
- Confirm the directory is writable and files are being created.

### 5) Inspect the running container

```bash
docker exec -it ai-chating-bot sh
```

Useful checks inside:

- `env | sort` (ensure secrets are present)
- `ls -la /app/logs`
- `ls -la /data`

## Production backup before update

```bash
cd /opt/ai-chating-bot
mkdir -p backups
docker compose stop bot
docker compose cp bot:/data/db.sqlite3 "./backups/db.sqlite3.$(date -u +%Y%m%dT%H%M%SZ)"
```

Then pull, rebuild, start, and verify according to `../../RUNBOOK.md`.

## Safe restart

```bash
docker compose restart bot
docker compose logs -f --tail=200 bot
```
