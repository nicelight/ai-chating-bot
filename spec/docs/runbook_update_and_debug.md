> Status banner: Operational update and debugging runbook. Canonical artifacts win on conflict; read `spec/README.md`, `spec/architecture.md`, `spec/l1-scope.md`, `spec/api/telegram-interface.yaml`, `spec/schemas/`, and `spec/errors/errors.yaml` first.

# Runbook: Updating and debugging (Docker)

## Updating the bot

From the deploy directory (example: `/opt/ai-chating-bot`):

1) Pull code updates (or copy the updated project files to the server):

```bash
cd /opt/ai-chating-bot
git pull
```

2) Rebuild and restart:

```bash
docker compose up -d --build
```

3) Confirm it is running:

```bash
docker compose ps
docker compose logs -f --tail=200 bot
```

Notes:

- SQLite is persisted under `./data` so upgrades keep state.
- DB migrations (adding missing columns, default backfills) run on startup in `src/database/database.py`.

## Debugging checklist

### 1) Container won’t start / restarts in a loop

```bash
docker compose ps
docker compose logs --tail=200 bot
```

Common causes:

- Missing `BOT_TOKEN` / `VOIDAI_API_KEY` → startup raises in `src/config.py`.
- Bad `.env` formatting (spaces, quotes, wrong newline) → variables not loaded.
- Filesystem permissions on `./logs` or `./data` (should be writable).

### 2) Telegram network errors (polling failures)

Symptoms in logs:

- timeouts
- cannot connect to `api.telegram.org:443`

Actions:

- Verify outbound connectivity and DNS from the server.
- Check proxy/firewall rules.
- If you run behind a corporate proxy, set system-wide proxy variables (and confirm `aiohttp` honours them).

### 3) VoidAI errors / empty model responses

Inspect bot logs and prompt log:

- `./logs/bot.log`
- `./logs/final_prompt.md`

Actions:

- Verify `VOIDAI_API_KEY` and `VOIDAI_MODEL`.
- If you see non-200 responses from VoidAI, check the logged status/body.

### 4) Persistence issues (lost context after restart)

Expected persisted snapshot location:

- `./logs/chats_history/for_startup/*.jsonl`

Actions:

- Ensure `./logs` is mounted (Compose mounts it to `/app/logs`).
- Confirm the directory is writable and files are being created.

### 5) Inspect the running container

```bash
docker exec -it ai-chating-bot sh
```

Useful checks inside:

- `env | sort` (ensure secrets are present)
- `ls -la /app/logs`
- `ls -la /data`

## Safe restart

```bash
docker compose restart bot
docker compose logs -f --tail=200 bot
```
