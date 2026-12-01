"""Turns customers' everyday words into the values stores use."""

_SIZE_WORDS = {
    "extra small": "XS",
    "x small": "XS",
    "xs": "XS",
    "small": "S",
    "s": "S",
    "medium": "M",
    "med": "M",
    "m": "M",
    "large": "L",
    "l": "L",
    "extra large": "XL",
    "x large": "XL",
    "xl": "XL",
    "double extra large": "XXL",
    "xx large": "XXL",
    "xxl": "XXL",
}


def normalize_size(size: str | None) -> str | None:
    """'medium' -> 'M', 'Extra-Large' -> 'XL'. Numbers like '9' and unknown words pass through."""
    if size is None:
        return None
    key = " ".join(size.lower().replace("-", " ").split())
    for suffix in (" size", " sized"):
        if key.endswith(suffix):
            key = key[: -len(suffix)]
    return _SIZE_WORDS.get(key, size.strip())
