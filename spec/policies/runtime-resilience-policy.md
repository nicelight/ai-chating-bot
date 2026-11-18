# Runtime Resilience Policy

## Scope

This policy defines process-level resilience for the Telegram bot runtime.

It applies to starting and maintaining the Telegram polling process. It does
not define retries for individual moderation actions, spam decisions, or LLM
provider calls when those behaviours are governed by narrower slice policies.

## Telegram Connectivity

Create the Telegram runtime and register its routers once per process.
While polling is running, rely on aiogram's built-in getUpdates backoff for
transient fetch-update failures.

If startup or polling exits with an error, log the failure, cancel background
jobs, close the Telegram client session, and let the error terminate the
process. The production Docker Compose `restart: unless-stopped` policy owns
process recovery. Do not recreate dispatchers and reattach the same routers
inside a process-level retry loop.

This deliberately accepts a short restart interruption and possible missed
messages. A direct Python invocation without an external supervisor does not
restart automatically.

## Fatal Errors

Non-transient failures must remain fatal and visible. This includes invalid bot
credentials, invalid configuration, database initialization failures, and code
errors that are not Telegram connectivity failures.

The runtime must not hide such failures behind an infinite reconnect loop.

## Architecture Boundary

Runtime resilience must stay a small infrastructure concern for the single bot
process. It must not introduce Redis, queues, supervisors, microservices, or a
separate worker fleet as an MVP requirement.
