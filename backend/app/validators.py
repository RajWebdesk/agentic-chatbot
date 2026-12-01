"""Small input checks shared by the API and the tool schemas."""


def reject_nul(value: str) -> str:
    """Refuse the NUL character (\\u0000).

    PostgreSQL cannot store it in text or JSON columns. Refusing it at the door gives
    a clean validation error instead of a server error later (see D-034).
    """
    if "\x00" in value:
        raise ValueError("Text contains an unsupported character")
    return value
