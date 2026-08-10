"""Turn job-description HTML into plain text worth embedding.

Job descriptions arrive as HTML from every ATS that supplies them, and two
things about that HTML matter downstream:

- **Structure is signal.** The requirements and responsibilities of a role are
  almost always a bullet list. Flattening `<li>` items into one run-on
  paragraph loses the boundaries between distinct requirements, which is
  exactly what a resume gets matched against. Bullets are preserved as `- `
  lines.
- **Boilerplate is noise, but it is not ours to remove.** EEO statements,
  benefits blurbs and company history all survive conversion. Deciding what's
  relevant is the scorer's job, not the parser's.

Stdlib only, deliberately: `html.parser` handles real-world malformed markup
well enough here, and this doesn't earn a fifth runtime dependency for a
project that currently has four.
"""
import html
import re
from html.parser import HTMLParser

# Content inside these never belongs in the text.
SKIP_TAGS = frozenset({'script', 'style', 'noscript', 'head', 'title'})

# Tags that imply a line break. Anything not listed is treated as inline, so
# `<strong>` and `<a>` don't fragment a sentence.
BLOCK_TAGS = frozenset({
    'address', 'article', 'aside', 'blockquote', 'br', 'div', 'dd', 'dl', 'dt',
    'fieldset', 'figure', 'footer', 'form', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6',
    'header', 'hr', 'li', 'main', 'nav', 'ol', 'p', 'pre', 'section', 'table',
    'tbody', 'td', 'tfoot', 'th', 'thead', 'tr', 'ul',
})

_BULLET = '\n- '


class _TextExtractor(HTMLParser):
    """Collect visible text, with block tags becoming line breaks."""

    def __init__(self):
        # convert_charrefs handles entities inside text nodes for us.
        super().__init__(convert_charrefs=True)
        self._parts: list[str] = []
        self._skip_depth = 0

    def handle_starttag(self, tag, attrs):
        if tag in SKIP_TAGS:
            self._skip_depth += 1
        elif tag == 'li':
            self._parts.append(_BULLET)
        elif tag in BLOCK_TAGS:
            self._parts.append('\n')

    def handle_endtag(self, tag):
        if tag in SKIP_TAGS:
            self._skip_depth = max(0, self._skip_depth - 1)
        elif tag in BLOCK_TAGS:
            self._parts.append('\n')

    def handle_data(self, data):
        if self._skip_depth == 0:
            self._parts.append(data)

    def text(self) -> str:
        return ''.join(self._parts)


def _looks_escaped(raw: str) -> bool:
    """True if the markup arrived escaped rather than as real tags.

    Greenhouse returns `&lt;h2&gt;...` where Gem returns `<h2>...`, and the
    same converter has to handle both. Unescaping unconditionally would
    corrupt a description that legitimately displays `&lt;` as text, so it's
    only done when there's escaped markup to recover.
    """
    return '&lt;' in raw or '&gt;' in raw


def html_to_text(raw: str) -> str:
    """Convert description HTML to plain text.

    Tolerates unescaped, escaped and malformed markup, and plain text that
    was never HTML at all.
    """
    if not raw:
        return ''

    if _looks_escaped(raw):
        raw = html.unescape(raw)

    extractor = _TextExtractor()
    try:
        extractor.feed(raw)
        extractor.close()
    except Exception:
        # A parser blowing up on one strange posting shouldn't take down a
        # run over hundreds. Fall back to a crude tag strip.
        return _collapse(re.sub(r'<[^>]+>', ' ', raw))

    return _collapse(extractor.text())


def _collapse(text: str) -> str:
    """Normalize whitespace without losing paragraph or bullet structure."""
    # Non-breaking spaces are everywhere in ATS HTML and are not word breaks
    # to any tokenizer that matters.
    text = text.replace('\xa0', ' ').replace('​', '')
    text = re.sub(r'[ \t\r\f\v]+', ' ', text)
    text = re.sub(r' *\n *', '\n', text)
    # Drop bullets that ended up with no content.
    text = re.sub(r'\n-(?=\n|$)', '', text)
    # Every block boundary emits a newline on both open and close, so nesting
    # and adjacency alone produce runs of them. One line break per boundary is
    # all the structure that survives embedding anyway, and collapsing to a
    # single newline keeps list items adjacent instead of double-spaced.
    text = re.sub(r'\n+', '\n', text)
    return text.strip()


def description_text(posting: dict) -> str:
    """Plain-text description for a posting, or '' if it doesn't carry one."""
    return html_to_text(posting.get('description_html') or '')
