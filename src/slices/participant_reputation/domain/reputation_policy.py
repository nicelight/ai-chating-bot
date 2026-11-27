from __future__ import annotations

import re


OTHER_KARMA_VIEW_THRESHOLD = 3

THANK_YOU_DICTIONARY = frozenset(
    {
        "спасибо",
        "спс",
        "благодарю",
        "спасибо большое",
        "спасибо тебе",
        "thanks",
        "thank you",
        "thx",
        "thumbs_up",
    }
)

_WHITESPACE_RE = re.compile(r"\s+")
_TRAILING_CHARACTERS = frozenset(
    {
        ".",
        "!",
        "?",
        "…",
        ",",
        ":",
        ";",
        ")",
        "]",
        "}",
        ">",
        "»",
        '"',
        "'",
        "”",
        "’",
        "🙂",
        "😊",
        "👍",
        "🙏",
    }
)
_THUMBS_UP_SKIN_TONES = frozenset(
    {
        "",
        "\U0001f3fb",
        "\U0001f3fc",
        "\U0001f3fd",
        "\U0001f3fe",
        "\U0001f3ff",
    }
)
_EMOJI_VARIATION_SELECTORS = ("\ufe0e", "\ufe0f")
_REACTION_SIGNAL_TOKENS = {
    "thumbs_up": "thumbs-up",
    "thumbs_down": "thumbs-down",
}
_THANK_YOU_TEXT_PHRASES = tuple(
    sorted(
        (phrase for phrase in THANK_YOU_DICTIONARY if phrase != "thumbs_up"),
        key=len,
        reverse=True,
    )
)


def _contains_dictionary_phrase(normalized: str) -> str | None:
    for phrase in _THANK_YOU_TEXT_PHRASES:
        pattern = r"(?<!\w)" + re.escape(phrase).replace(r"\ ", r"\s+") + r"(?!\w)"
        if re.search(pattern, normalized):
            return phrase
    return None


def normalize_thank_you_text(text: str) -> str:
    normalized = _WHITESPACE_RE.sub(" ", text.strip().casefold().replace("ё", "е"))
    if is_thumbs_up_reaction_emoji(normalized):
        return "thumbs_up"
    while normalized and normalized[-1] in _TRAILING_CHARACTERS:
        normalized = normalized[:-1]
    normalized = normalized.rstrip()
    return _contains_dictionary_phrase(normalized) or normalized


def is_thank_you_text(text: str) -> bool:
    if "\n" in text or "\r" in text:
        return False
    collapsed = _WHITESPACE_RE.sub(" ", text.strip().casefold().replace("ё", "е"))
    if len(collapsed) > 64:
        return False
    normalized = normalize_thank_you_text(text)
    return (
        bool(normalized)
        and normalized in THANK_YOU_DICTIONARY
    )


def build_reputation_event_key(telegram_chat_id: int, telegram_message_id: int) -> str:
    if telegram_message_id < 1:
        raise ValueError("telegram_message_id must be a positive Telegram message id")
    return (
        f"telegram-group:{telegram_chat_id}:message:"
        f"{telegram_message_id}:reputation-event"
    )


def build_reaction_reputation_event_key(
    telegram_chat_id: int,
    telegram_message_id: int,
    actor_user_id: int,
    reaction_signal: str = "thumbs_up",
) -> str:
    if actor_user_id < 1:
        raise ValueError("actor_user_id must be a positive Telegram user id")
    try:
        reaction_token = _REACTION_SIGNAL_TOKENS[reaction_signal]
    except KeyError as exc:
        raise ValueError("reaction_signal must be thumbs_up or thumbs_down") from exc
    return (
        f"{build_reputation_event_key(telegram_chat_id, telegram_message_id)}:"
        f"reaction-{reaction_token}:{actor_user_id}"
    )


def build_manual_karma_adjustment_event_key(
    telegram_chat_id: int,
    telegram_message_id: int,
) -> str:
    return (
        f"{build_reputation_event_key(telegram_chat_id, telegram_message_id)}:"
        "manual-karma-adjustment"
    )


def build_profanity_penalty_event_key(
    telegram_chat_id: int,
    telegram_message_id: int,
) -> str:
    return (
        f"{build_reputation_event_key(telegram_chat_id, telegram_message_id)}:"
        "profanity-penalty"
    )


def is_thumbs_up_reaction_emoji(emoji: str) -> bool:
    emoji = _strip_emoji_variation_selectors(emoji)
    return _is_reaction_emoji_with_supported_skin_tone(emoji, "\U0001f44d")


def is_thumbs_down_reaction_emoji(emoji: str) -> bool:
    emoji = _strip_emoji_variation_selectors(emoji)
    return _is_reaction_emoji_with_supported_skin_tone(emoji, "\U0001f44e")


def normalize_reputation_reaction_emoji(emoji: str) -> str | None:
    if is_thumbs_up_reaction_emoji(emoji):
        return "thumbs_up"
    if is_thumbs_down_reaction_emoji(emoji):
        return "thumbs_down"
    return None


def _strip_emoji_variation_selectors(emoji: str) -> str:
    for selector in _EMOJI_VARIATION_SELECTORS:
        emoji = emoji.replace(selector, "")
    return emoji


def _is_reaction_emoji_with_supported_skin_tone(emoji: str, base: str) -> bool:
    return (
        len(emoji) in {1, 2}
        and emoji.startswith(base)
        and emoji[1:] in _THUMBS_UP_SKIN_TONES
    )
