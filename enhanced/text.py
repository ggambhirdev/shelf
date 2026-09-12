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

# Chunking defaults. Job descriptions routinely run past an embedding model's
# context, and even when they fit, a single vector over 5000 characters of
# company blurb, requirements and benefits averages the relevant part away.
CHUNK_SIZE = 1500
CHUNK_OVERLAP = 200

# Chunks shorter than this are dropped. A stray heading like "Requirements" is
# a near-perfect match for a keyword like "requirements" while saying nothing
# about the job, and without a floor it would outscore the real content.
MIN_CHUNK_CHARS = 200

HEADING_TAGS = frozenset({'h1', 'h2', 'h3', 'h4', 'h5', 'h6'})

# Headings whose sections describe the actual job. Scoring only these is what
# stops a company's standard blurb from deciding the ranking: every posting
# from one employer shares that blurb, so including it makes the scores
# separate employers rather than roles.
ROLE_HEADING_PATTERNS = [
    r"what you'?ll (?:do|be doing|work on|build|own|achieve)",
    r"what you will (?:do|be doing)",
    r"what you'?ll bring", r"what you bring",
    r"responsibilit", r"about the role", r"your role", r"role overview",
    r"requirement", r"qualification", r"who you are", r"about you",
    r"we'?re looking for", r"looking for", r"you'?ll need",
    r"skills", r"experience", r"day[ -]to[ -]day",
    r"minimum", r"preferred", r"nice to have", r"what we expect",
    # Employers phrase the same section in the third person surprisingly
    # often — "What our Software Engineer Interns do", "Key qualities in
    # great candidates" — and missing those costs the whole selection.
    r"what (?:our|the)[^\n]{0,60}?\bdo(?:es)?\b",
    r"interns? do", r"qualit(?:y|ies)", r"candidate", r"your impact",
]

# Headings that are reliably not about the job. Used only as a fallback, when
# a posting has headings but none of them look like role sections.
BOILERPLATE_HEADING_PATTERNS = [
    r"about (?:us|the company|our|stripe|ramp)", r"who we are",
    r"our (?:mission|story|values|team|culture)", r"why (?:join|work)",
    r"benefit", r"perk", r"compensation", r"pay and benefit", r"salary",
    r"equal opportunit", r"eeo", r"diversity", r"inclusion", r"belonging",
    r"privacy", r"accommodat", r"legal", r"disclaimer", r"notice",
    r"in[ -]office", r"how to apply", r"interview process", r"hiring process",
    r"visa", r"sponsorship", r"role details",
]

_ROLE_HEADING_RE = re.compile('|'.join(ROLE_HEADING_PATTERNS), re.IGNORECASE)
_BOILERPLATE_HEADING_RE = re.compile(
    '|'.join(BOILERPLATE_HEADING_PATTERNS), re.IGNORECASE
)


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


class _SectionExtractor(HTMLParser):
    """Split a description into (heading, body) pairs at its headings.

    Text before the first heading becomes a section with an empty heading.
    """

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.sections: list[tuple[str, str]] = []
        self._heading = ''
        self._body: list[str] = []
        self._heading_parts: list[str] = []
        self._in_heading = False
        self._skip_depth = 0

    def _flush(self) -> None:
        body = ''.join(self._body)
        if self._heading or body.strip():
            self.sections.append((self._heading, body))
        self._body = []

    def handle_starttag(self, tag, attrs):
        if tag in SKIP_TAGS:
            self._skip_depth += 1
        elif tag in HEADING_TAGS:
            # A heading closes the previous section before opening the next.
            self._flush()
            self._in_heading = True
            self._heading_parts = []
        elif tag == 'li':
            self._body.append(_BULLET)
        elif tag in BLOCK_TAGS:
            self._body.append('\n')

    def handle_endtag(self, tag):
        if tag in SKIP_TAGS:
            self._skip_depth = max(0, self._skip_depth - 1)
        elif tag in HEADING_TAGS:
            self._in_heading = False
            self._heading = ''.join(self._heading_parts).strip()
        elif tag in BLOCK_TAGS:
            self._body.append('\n')

    def handle_data(self, data):
        if self._skip_depth:
            return
        if self._in_heading:
            self._heading_parts.append(data)
        else:
            self._body.append(data)

    def close(self):
        super().close()
        self._flush()


def sections(raw: str) -> list[tuple[str, str]]:
    """Split description HTML into (heading, text) sections."""
    if not raw:
        return []
    if _looks_escaped(raw):
        raw = html.unescape(raw)

    extractor = _SectionExtractor()
    try:
        extractor.feed(raw)
        extractor.close()
    except Exception:
        return []

    result = []
    for heading, body in extractor.sections:
        text = _collapse(body)
        if heading or text:
            result.append((heading, text))
    return result


def role_text(raw: str) -> str:
    """The part of a description that is actually about the job.

    Three tiers, because job descriptions are not consistently structured:

    1. If any heading names a role section, keep only those. This is the case
       that matters — it drops the company blurb, the benefits and the EEO
       statement, which are identical across every posting an employer has.
    2. If there are headings but none look like role sections, keep everything
       except the headings that are recognizably boilerplate.
    3. If there are no headings at all, there is nothing to select on, so use
       the whole description.
    """
    parsed = sections(raw)
    if not parsed:
        return html_to_text(raw)

    role = [(h, b) for h, b in parsed if h and _ROLE_HEADING_RE.search(h)]
    if role:
        return _join_sections(role)

    kept = [
        (h, b) for h, b in parsed
        if not (h and _BOILERPLATE_HEADING_RE.search(h))
    ]
    # Text before the first heading is nearly always the company introduction
    # in a posting that has headings at all. Dropped only when enough titled
    # content survives without it, so a posting whose body happens to sit
    # above its first heading doesn't lose everything.
    titled = [(h, b) for h, b in kept if h]
    if titled and sum(len(b) for _, b in titled) >= MIN_CHUNK_CHARS:
        kept = titled

    if kept:
        return _join_sections(kept)

    return html_to_text(raw)


def _join_sections(parts: list[tuple[str, str]]) -> str:
    out = []
    for heading, body in parts:
        if heading:
            out.append(heading)
        if body:
            out.append(body)
    return '\n'.join(out).strip()


def role_description_text(posting: dict) -> str:
    """Role-relevant text for a posting, or '' if it carries no description."""
    return role_text(posting.get('description_html') or '')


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


def _split_oversized(paragraph: str, size: int, overlap: int) -> list[str]:
    """Hard-split a paragraph that is on its own longer than one chunk."""
    if len(paragraph) <= size:
        return [paragraph]
    step = max(1, size - overlap)
    return [paragraph[i:i + size] for i in range(0, len(paragraph), step)]


def chunk(
    text: str,
    size: int = CHUNK_SIZE,
    overlap: int = CHUNK_OVERLAP,
    min_chars: int = MIN_CHUNK_CHARS,
) -> list[str]:
    """Split a description into overlapping chunks on paragraph boundaries.

    Splitting on paragraphs rather than at a fixed offset keeps requirements
    and responsibilities intact instead of cutting them mid-sentence. The
    overlap means a requirement that straddles a boundary still appears whole
    in one of the two chunks.

    Returns [] for empty input. A description too short to clear `min_chars`
    is returned as a single chunk rather than nothing: the floor exists to
    suppress fragments *alongside* real content, not to discard a genuinely
    terse posting.
    """
    text = (text or '').strip()
    if not text:
        return []

    paragraphs: list[str] = []
    for para in text.split('\n'):
        if para.strip():
            paragraphs.extend(_split_oversized(para.strip(), size, overlap))

    chunks: list[str] = []
    buffer = ''
    for para in paragraphs:
        if buffer and len(buffer) + 1 + len(para) > size:
            chunks.append(buffer)
            tail = buffer[-overlap:] if overlap else ''
            # Carrying the tail over is what stops a requirement that straddles
            # a boundary from being split across two chunks. It is dropped when
            # the incoming paragraph is already large enough that prepending it
            # would push the chunk past `size` — an oversized chunk risks
            # silent truncation by the embedding model, which is worse than
            # losing the overlap.
            if tail and len(tail) + 1 + len(para) <= size:
                buffer = f'{tail}\n{para}'
            else:
                buffer = para
        else:
            buffer = f'{buffer}\n{para}' if buffer else para

    if buffer.strip():
        chunks.append(buffer)

    kept = [c.strip() for c in chunks if len(c.strip()) >= min_chars]
    return kept or [text]
