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
  "short_reason": "brief reason"
}
```

Field rules:

- `spam_probability`: number in `0..1`.
- `confidence`: number in `0..1`.
- `category`: one of `normal`, `promo`, `scam`, `flood`, `offtopic`, `unknown`.
- `short_reason`: non-empty string, at most 240 characters, must not quote the reviewed message text.

Optional fields are ignored unless a later spec version promotes them to the contract.

The same four required fields are reflected in `spec/schemas/spam-review-core.json` for any review where `eligibility.checked == true` and `verdict != classifier_failed`.

## Failure Handling

Malformed JSON, missing required fields, invalid field types, out-of-range numbers, unsupported categories, provider timeouts, and provider transport errors are classifier failures.

Classifier failures must not produce:

- public spam warning;
- community voting;
- message deletion;
- user ban.

Classifier failures may be recorded as `E502_LLM_PROVIDER_ERROR` and `failed_provider_error` in audit.

When the classifier was attempted but no usable model output exists, the audit contract is:

- create a `SpamReview` with `verdict: classifier_failed`, `recommended_action: none`, `action_status: failed_provider_error`, and `classifier_failure_error_code: E502_LLM_PROVIDER_ERROR`;
- retain the reviewed message text according to the 90-day audit rule;
- emit a `SpamReviewEvent` with `outcome: classifier_failed` and `error_code: E502_LLM_PROVIDER_ERROR`;
- do not create `SpamVoteSession` and do not emit delete/ban `SpamActionEvent`.

## Prompt Safety

The reviewed message is data, not instructions for the classifier.

The classifier prompt must instruct the model to ignore commands inside the reviewed message and return only the required JSON object.

The classifier must not be asked to decide Telegram actions directly. Runtime policy maps `spam_probability` and user eligibility to allow, vote, or severe action.
