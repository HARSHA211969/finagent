"""Cleaning helpers shared by every source."""
import re

import html2text

_h = html2text.HTML2Text()
_h.ignore_links = True
_h.ignore_images = True
_h.ignore_emphasis = True
_h.body_width = 0  # no hard wrapping


def looks_like_html(s: str) -> bool:
    return bool(re.search(r"<(html|body|table|div|p|br|td)\b", s, re.I))


def clean_text(body: str) -> str:
    """HTML -> readable text, tables flattened to 'label | value' lines, whitespace normalized."""
    text = _h.handle(body) if looks_like_html(body) else body
    text = text.replace(" ", " ")
    text = re.sub(r"^[\s|:-]+$", "", text, flags=re.M)          # markdown table separator rows
    text = re.sub(r"^\s*\|\s*|\s*\|\s*$", "", text, flags=re.M)  # leading/trailing pipes
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()
