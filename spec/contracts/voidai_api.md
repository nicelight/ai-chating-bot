# VoidAI External Service Contract

> Historical VoidAI reference. The active native OpenAI integration is specified in
> `spec/policies/llm-provider-policy.md`; use `RUNBOOK.md` for current configuration.

> Reference notice: this file describes the upstream VoidAI-compatible provider integration used by the implementation. It is not the canonical public product API. The canonical L1 product API is `spec/api/telegram-interface.yaml`; canonical L1 schemas are in `spec/schemas/`; shared errors are in `spec/errors/errors.yaml`. If this file conflicts with canonical L1 artifacts, the canonical artifacts win.

**Version**: 1.0
**Source**: `src/services/voidai_api.py`

## Overview
This document defines the contract for the upstream LLM service provider `VoidAI`. The bot acts as a client consuming this API.

## Connection Details
*   **Endpoint**: `POST https://api.voidai.app/v1/chat/completions`
*   **Auth Header**: `Authorization: Bearer <VOIDAI_API_KEY>`
*   **Content-Type**: `application/json`
*   **Timeout**: total 120s, connect 15s, socket read 120s

## Request Schema

```json
{
  "model": "gpt-4o-mini",  // Configurable via VOIDAI_MODEL env var (default comes from src/config.py)
  "messages": [
    {
      "role": "system",
      "content": "<string>" // PromptPayload.system: group role + stable behaviour rules + shared answer rules
    },
    {
      "role": "user",
      "content": "<string>" // PromptPayload.user: goal + history + one mode-specific instruction block
    }
  ]
}
```

## Response Schema (Success 200)

```json
{
  "choices": [
    {
      "message": {
        "content": "<string>" // The generated response text
      }
    }
  ]
}
```

## Error Handling
*   **Non-200 Status**: Logged as error, returns `None` to internal logic.
*   **Network/Timeout Exception**: Logged as exception, returns `None`.
*   **No-op Marker**: For inactivity prompts only, the internal caller may suppress Telegram output when the successful response content is exactly `__NO_REPLY__`.
