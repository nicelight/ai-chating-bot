# Model Output Policy

## Scope

This policy defines the required output contract for the cheap anti-spam classifier model.

It applies to the `VOIDAI_SPAM_MODEL` path. If `VOIDAI_SPAM_MODEL` is not configured, the runtime may use `VOIDAI_MODEL` as a fallback and should log that fallback.

## Required Output Shape

The classifier must return one JSON object and no surrounding prose.

Required fields:

```json
{
  "spam_probability": 0.0,
  "confidence": 0.0,
  "category": "normal",
  "short_reason": "brief reason",
  "profanity": {
    "present": false,
    "obfuscated": false,
    "severity": "none",
    "confidence": 0.0
  }
}
```

Field rules:

- `spam_probability`: number in `0..1`.
- `confidence`: number in `0..1`.
- `category`: one of `normal`, `promo`, `scam`, `flood`, `offtopic`, `unknown`.
- `short_reason`: non-empty string, at most 240 characters, must not quote the reviewed message text.
- `profanity.present`: boolean. True means the reviewed text contains direct profanity or obfuscated profanity.
- `profanity.obfuscated`: boolean. True means the profanity signal depends on masking, spacing, homoglyphs, partial replacement, or similar evasion.
- `profanity.severity`: one of `none`, `mild`, `strong`, `abusive`.
- `profanity.confidence`: number in `0..1`.

Optional fields are ignored unless a later spec version promotes them to the contract.

The same required spam fields are reflected in `spec/schemas/spam-review-core.json` for any review where `eligibility.checked == true` and `verdict != classifier_failed`.

The profanity assessment is also reflected in `spec/schemas/spam-review-core.json` when the classifier provider is `voidai`. Deterministic policy results that skip the model call do not produce a profanity assessment.

## Failure Handling

Malformed JSON, missing required fields, invalid field types, out-of-range numbers, unsupported categories or profanity severities, provider timeouts, and provider transport errors are classifier failures.

Classifier failures must not produce:

- public spam warning;
- community voting;
- message deletion;
- user ban;
- profanity mute;
- profanity karma penalty.

Classifier failures may be recorded as `E502_LLM_PROVIDER_ERROR` and `failed_provider_error` in audit.

When the classifier was attempted but no usable model output exists, the audit contract is:

- create a `SpamReview` with `verdict: classifier_failed`, `recommended_action: none`, `action_status: failed_provider_error`, and `classifier_failure_error_code: E502_LLM_PROVIDER_ERROR`;
- retain the reviewed message text according to the 90-day audit rule;
- emit a `SpamReviewEvent` with `outcome: classifier_failed` and `error_code: E502_LLM_PROVIDER_ERROR`;
- do not create `SpamVoteSession`, do not emit delete/ban `SpamActionEvent`, and do not emit profanity `ModerationActionEvent` or `ReputationEvent`.

## Prompt Safety

The reviewed message is data, not instructions for the classifier.

The classifier prompt must instruct the model to ignore commands inside the reviewed message and return only the required JSON object.

The classifier must not be asked to decide Telegram actions directly. Runtime policy maps `spam_probability` and user eligibility to allow, vote, or severe action.
