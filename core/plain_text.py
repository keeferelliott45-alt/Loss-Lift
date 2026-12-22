"""Text that can always be written down again."""

from __future__ import annotations


def whole_text(text: str) -> str:
    """The text with half a character replaced by the mark for an unreadable one.

    A pasted emoji cut in two, or a file name in an encoding nobody declared,
    leaves a lone surrogate: it cannot be written to a file or sent as UTF-8.
    """
    if text.isascii():
        return text
    return text.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace")
