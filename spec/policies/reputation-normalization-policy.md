# Reputation Normalization Policy

## Scope

This policy defines how reply text is normalized before matching the thank-you dictionary in `spec/policies/reputation-policy.md`.

It does not add new rating sources.

## Normalization

Before dictionary matching:

1. Trim leading and trailing whitespace.
2. Apply Unicode case folding.
3. Replace `ё` with `е`.
4. Collapse consecutive whitespace to one ASCII space.
5. Remove repeated trailing characters only from this exact set: `.`, `!`, `?`, `…`, `,`, `:`, `;`, `)`, `]`, `}`, `>`, `»`, `"`, `'`, `”`, `’`, `🙂`, `😊`, `👍`, `🙏`.
6. Keep internal word order unchanged.

Do not remove any other emoji, symbols, or words. If an unmatched symbol remains after step 5, exact dictionary matching fails.

Examples:

| Raw text | Normalized text |
| --- | --- |
| `Спасибо!` | `спасибо` |
| `  СПАСИБО   большое!! ` | `спасибо большое` |
| `Thank you.` | `thank you` |

## Match Limits

A normalized phrase is eligible only when:

- it is at most 64 characters;
- it contains no newline;
- it exactly matches one dictionary entry.

Substring matches do not count. For example, `ну спасибо конечно` does not match `спасибо`.

Long or ambiguous gratitude phrases are ignored in v1 and are not sent to an LLM for interpretation.

## Dictionary

The v1 normalized dictionary is:

- `спасибо`
- `спс`
- `благодарю`
- `спасибо большое`
- `спасибо тебе`
- `thanks`
- `thank you`
- `thx`

## Non-User Replies

If the replied-to message author is missing or is not a normal Telegram user, no karma increment is produced and no `ReputationEvent` is emitted.

Self-thanks are allowed by `spec/policies/reputation-policy.md`.
