"""Does a product variant have the options a customer asked for? One rule for every store platform (D-101)."""

from collections.abc import Mapping

from app.tools.normalize import normalize_size


def _name(name: str) -> str:
    return " ".join(name.lower().replace("colour", "color").split())


def _value(name: str, value: str) -> str:
    """A size is compared in its short form on BOTH sides: a store listing "Small" has the size the customer called "S"."""
    value = " ".join(value.split())
    return (normalize_size(value) or value).lower() if "size" in name else value.lower()


def options_match(options: Mapping[str, str], wanted: Mapping[str, str]) -> bool:
    """True if every wanted option is there. "size" also finds a store's "Shoe Size" when that is the only such option."""
    have = {_name(key): value for key, value in options.items()}
    for key, value in wanted.items():
        name = _name(key)
        if name not in have:
            close = [other for other in have if name in other.split()]
            if len(close) == 1:
                name = close[0]
        if name not in have or _value(name, have[name]) != _value(name, value):
            return False
    return True
