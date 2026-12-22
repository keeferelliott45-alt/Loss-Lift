"""Pictures of the carriers' pages, drawn once and kept.

A click on a figure has to show its page at once, so a drawn page is held as
the data URL the screen uses. The store is bounded by bytes and lives in
memory only: it is emptied when the account is closed.
"""

from __future__ import annotations

import base64
from collections import OrderedDict
from pathlib import Path

#: Wide enough to read a six-point figure when the page is enlarged.
PAGE_WIDTH = 1600
#: A scan is a photograph: as a PNG it runs to megabytes, as a JPEG it does not.
JPEG_QUALITY = 80
PNG_LIMIT = 700 * 1024
KEEP_BYTES = 64 * 1024 * 1024


def draw_page(path: str | Path, page: int, width: int = PAGE_WIDTH) -> str | None:
    """One page as a data URL, or None when it cannot be shown."""
    import pymupdf

    try:
        with pymupdf.open(str(path), filetype="pdf") as document:
            if not 1 <= page <= document.page_count:
                return None
            sheet = document[page - 1]
            scale = width / max(sheet.rect.width, sheet.rect.height * 0.5, 1.0)
            picture = sheet.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False)
            kind, data = "png", b""
            if not _is_photograph(sheet):
                data = picture.tobytes("png")
            if not data or len(data) > PNG_LIMIT:
                kind, data = "jpeg", picture.tobytes("jpeg", jpg_quality=JPEG_QUALITY)
    except Exception:  # noqa: BLE001 - an unreadable or deleted file has no picture
        return None
    return f"data:image/{kind};base64," + base64.b64encode(data).decode("ascii")


def _is_photograph(sheet) -> bool:
    """Whether pictures cover most of the page, as they do on a scan."""
    area = abs(sheet.rect.get_area()) or 1.0
    return any(abs((sheet.rect & info["bbox"]).get_area()) > area / 2
               for info in sheet.get_image_info())


class PageStore:
    """Drawn pages by document and number, the least recently used let go first."""

    def __init__(self, keep_bytes: int = KEEP_BYTES) -> None:
        self._keep = keep_bytes
        self._pages: OrderedDict[tuple[str, int], str] = OrderedDict()
        self._size = 0

    def get(self, document_id: str, path: str | Path, page: int) -> str | None:
        key = (document_id, page)
        if key in self._pages:
            self._pages.move_to_end(key)
            return self._pages[key]
        image = draw_page(path, page)
        if image is not None:
            self._pages[key] = image
            self._size += len(image)
            while self._size > self._keep and len(self._pages) > 1:
                self._size -= len(self._pages.popitem(last=False)[1])
        return image

    def __contains__(self, key: tuple[str, int]) -> bool:
        return key in self._pages

    def __len__(self) -> int:
        return len(self._pages)

    @property
    def full(self) -> bool:
        return self._size > self._keep * 3 // 4

    def clear(self) -> None:
        self._pages.clear()
        self._size = 0
