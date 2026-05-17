# Runtime Resilience Policy

## Scope

This policy defines process-level resilience for the Telegram bot runtime.

It applies to starting and maintaining the Telegram polling process. It does
not define retries for individual moderation actions, spam decisions, or LLM
provider calls when those behaviours are governed by narrower slice policies.

## Telegram Connectivity

The bot process must not exit only because Telegram network connectivity is
temporarily unavailable during runtime startup or polling bootstrap.

Transient Telegram connectivity failures include network transport errors,
Telegram server errors, retry-after responses, and request timeouts.

When a transient Telegram connectivity failure happens before or around polling
startup, the runtime must:

- log a compact operator-visible retry message;
- keep detailed exception diagnostics in durable logs;
- close the failed Telegram client session;
- cancel per-attempt background jobs before retrying;
- retry with bounded backoff instead of terminating the process.

Once aiogram polling is running, the runtime may rely on aiogram's built-in
getUpdates backoff for fetch-update failures.

## Fatal Errors

Non-transient failures must remain fatal and visible. This includes invalid bot
credentials, invalid configuration, database initialization failures, and code
errors that are not Telegram connectivity failures.

The runtime must not hide such failures behind an infinite reconnect loop.

## Architecture Boundary

Runtime resilience must stay a small infrastructure concern for the single bot
process. It must not introduce Redis, queues, supervisors, microservices, or a
separate worker fleet as an MVP requirement.
