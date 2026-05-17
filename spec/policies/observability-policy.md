# Observability Policy

## Scope

This policy defines terminal logging expectations for runtime operators.

It applies to process console output produced while the bot is running. Durable
file logs, audit records, and debug stores may retain detailed diagnostic data
needed for incident investigation.

## Debug Mode

Debug mode is controlled by the project's existing `.env` `DEBUG` setting and
the true values already supported by runtime configuration.

When debug mode is active, terminal output may include low-level diagnostic
identifiers and full audit/debug records, including values such as
`telegram-group:...:message:...`, event keys, provider diagnostics, raw or
detailed Telegram ids, model/provider ids, and other correlation identifiers.

## Normal Mode

When debug mode is not active, terminal output must be compact and
human-readable for an operator watching the bot process.

Every normal-mode terminal log line must start with a human-readable timestamp.

If the terminal supports ANSI color, normal output should use restrained color
to distinguish levels and major action categories. Lack of ANSI support must
not make the output unreadable.

Normal terminal output must avoid:

- low-level event/debug identifiers, event keys, and internal correlation ids;
- sensitive message text from Telegram participants;
- full audit/debug records intended for diagnostics rather than live operation.

Normal terminal output may include non-sensitive summaries, group names,
participant display names, action names, verdict labels, probabilities, counts,
and high-level failure reasons when they help the operator understand what the
bot is doing.

Normal terminal summaries should be written in Russian for the human-readable
message text. Anti-spam vote and moderation summaries should prefer concise
phrasing that names the affected group when known and avoids filler words such
as generic "action succeeded" text.

## Major Actions

Normal terminal output must keep these major actions visible:

- startup, shutdown, and fatal errors;
- group message observed;
- assistant prompt/request/response/suppression;
- spam review verdict;
- spam vote lifecycle, including start, vote update, resolution, expiration,
  and closed-session rejection;
- moderation action;
- group-local member state and reputation changes;
- provider errors, provider fallback, and missing-provider configuration.

## Diagnostic Detail

Durable file logs may stay detailed even when normal terminal output is compact.

When detailed diagnostics are needed in the terminal, operators should enable
debug mode instead of exposing low-level identifiers or sensitive message text in
normal mode.
