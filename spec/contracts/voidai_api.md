# VoidAI External Service Contract

**Version**: 1.0
**Source**: `src/services/voidai_api.py`

## Overview
This document defines the contract for the upstream LLM service provider `VoidAI`. The bot acts as a client consuming this API.

## Connection Details
*   **Endpoint**: `POST https://api.voidai.app/v1/chat/completions`
*   **Auth Header**: `Authorization: Bearer <VOIDAI_API_KEY>`
*   **Content-Type**: `application/json`

## Request Schema

```json
{
  "model": "gpt-4o-mini",  // Configurable via VOIDAI_MODEL env var
  "messages": [
    {
      "role": "system",
      "content": "<string>" // Derived from AiConversationSettings.role
    },
    {
      "role": "user",
      "content": "<string>" // Constructed prompt from history + goal + rules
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
*   **Network Exception**: Logged as exception, returns `None`.
