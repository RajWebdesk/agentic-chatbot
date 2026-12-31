"""The fixed list of colours a picture can be saved with and searched by, so that the two always speak the same words."""

COLOURS = (
    "black", "white", "grey", "red", "orange", "yellow", "green", "teal", "blue", "purple", "pink", "brown", "beige",
    "gold", "silver",
)

# Colours a customer asking for one would also be glad to see, listed after it and said to be close, not the same.
CLOSE_COLOURS = {"green": ("teal",), "blue": ("teal",)}
