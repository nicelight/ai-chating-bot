# Reputation Normalization Policy

## Scope

This policy defines how reply text is normalized before matching the thank-you dictionary in `spec/policies/reputation-policy.md`.

Standalone thumbs-up reply text normalizes to `thumbs_up`.

## Normalization

Before dictionary matching:

1. Trim leading and trailing whitespace.
2. Apply Unicode case folding.
3. Replace `ё` with `е`.
4. Collapse consecutive whitespace to one ASCII space.
5. If the normalized text is a standalone thumbs-up emoji, with or without emoji variation selector and supported skin tone modifier, normalize it to `thumbs_up`.
6. Remove repeated trailing characters only from this exact set: `.`, `!`, `?`, `…`, `,`, `:`, `;`, `)`, `]`, `}`, `>`, `»`, `"`, `'`, `”`, `’`, `🙂`, `😊`, `👍`, `🙏`.
7. Keep internal word order unchanged.

Do not remove any other emoji, symbols, or words. If an unmatched symbol remains after step 6, exact dictionary matching fails.

Examples:

| Raw text | Normalized text |
| --- | --- |
| `Спасибо!` | `спасибо` |
| `  СПАСИБО   большое!! ` | `спасибо большое` |
| `Thank you.` | `thank you` |
| `👍` | `thumbs_up` |
| `ну спасибо конечно` | `спасибо` |

## Match Limits

A normalized phrase is eligible only when:

- it is at most 64 characters;
- it contains no newline;
- it exactly matches one dictionary entry, or contains one dictionary text phrase bounded by word boundaries.

Unbounded substring matches do not count. For example, `неспасибо` does not match `спасибо`.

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
- `thumbs_up`

## Non-User Targets

If the replied-to or reacted-to message author is missing or is not a normal Telegram user, no karma increment is produced and no `ReputationEvent` is emitted.

Self-thanks are rejected by `spec/policies/reputation-policy.md`; normalization does not bypass actor eligibility or influence quotas.
