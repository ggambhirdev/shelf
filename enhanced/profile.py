"""What enhanced mode scores job descriptions *against*.

Two modes, and they are two modes rather than a feature and a fallback:

- **resume mode** (`--resume`, optionally `--extra`): the resume is the primary
  signal; the configured keywords stay on as a secondary one.
- **keyword mode** (no `--resume`): `filters.relevant_keywords` is the whole
  signal. This is a real mode — it gives semantic matching over the config the
  user already wrote.

Both produce a `Profile`, and both run through the same weighted blend later;
keyword mode simply forces the weights to 0.0 / 1.0. Downstream code should
never branch on mode to decide how to score — only on `Profile.weights`.

PDF is the expected resume input because it's what people have on hand.
`.md` / `.txt` are accepted too, and are the documented escape hatch when a
PDF won't extract cleanly — which is why extraction failures are loud, name
the check that tripped, and say so.
"""
import re
import statistics
from dataclasses import dataclass
from pathlib import Path

from . import EnhancedError

# Minimum extracted length for a resume, in characters. A real one-page resume
# is 2000+; 400 is low enough to never fire on a terse legitimate one and high
# enough to catch a scanned PDF that yielded nothing but a header.
MIN_PROFILE_CHARS = 400

# PDF-only sanity thresholds, each aimed at a specific way extraction fails:
# too few words means a scan with no text layer at all, and too few letters
# means a text layer that decoded to garbage. Applied in _validate_pdf_text.
MIN_PDF_TOKENS = 50
MIN_ALPHA_RATIO = 0.5

# How much of the extracted text to show back to the user on failure.
PREVIEW_CHARS = 200

TEXT_SUFFIXES = ('.md', '.txt')
PDF_SUFFIXES = ('.pdf',)
RESUME_SUFFIXES = PDF_SUFFIXES + TEXT_SUFFIXES
EXTRA_SUFFIXES = TEXT_SUFFIXES

# Heading inserted between the resume and --extra content, so the embedding
# model sees a boundary rather than one run-on document.
EXTRA_HEADING = '## Additional context'

# Short and acronym keywords embed badly as bare strings — "ai", "qa" and
# "sre" are close to noise on their own, and the whole point of keyword mode
# is that the vector means something. Expanded before embedding; users can
# override or extend this via `enhanced.keyword_expansions`.
#
# Deliberately conservative: only terms whose expansion is unambiguous in a
# job-search context. "cv" is left out precisely because it isn't.
KEYWORD_EXPANSIONS = {
    'ai': 'artificial intelligence',
    'ml': 'machine learning',
    'nlp': 'natural language processing',
    'qa': 'quality assurance and software testing',
    'sre': 'site reliability engineering',
    'hpc': 'high performance computing',
    'ui': 'user interface',
    'ux': 'user experience',
    'api': 'application programming interfaces',
    'os': 'operating systems',
    'db': 'databases',
}


class ProfileInputError(EnhancedError):
    """A bad input combination, path, or extension. Message is self-contained."""


class ProfileExtractionError(EnhancedError):
    """A file was found and read, but its contents can't be used.

    Carries the specific check that tripped and a preview of what *was*
    extracted, because "your resume didn't work" without either of those is
    the kind of error people can't act on.
    """

    def __init__(self, check: str, path: Path, problem: str, fix: str, extracted: str = ''):
        self.check = check
        self.path = path
        self.problem = problem
        self.fix = fix
        self.extracted = extracted

        lines = [
            f"Could not use {path}.",
            f"  check:   {check}",
            f"  problem: {problem}",
        ]
        if extracted.strip():
            lines.append(f"  got:     {_preview(extracted)}")
        else:
            lines.append("  got:     (nothing)")
        lines.append(f"  fix:     {fix}")
        super().__init__("\n".join(lines))


@dataclass(frozen=True)
class Profile:
    """Everything enhanced mode compares a job description against."""

    mode: str                       # 'resume' | 'keyword'
    text: str                       # profile document; '' in keyword mode
    keywords: tuple[str, ...]       # expanded; used in both modes
    weights: dict                   # effective weights, already mode-adjusted
    resume_path: Path | None = None
    extra_path: Path | None = None

    @property
    def uses_resume(self) -> bool:
        return self.mode == 'resume'


def _preview(text: str) -> str:
    """Collapse whitespace and truncate, for echoing back in an error."""
    collapsed = re.sub(r'\s+', ' ', text).strip()
    if len(collapsed) > PREVIEW_CHARS:
        collapsed = collapsed[:PREVIEW_CHARS] + '…'
    return f'"{collapsed}"'


def _fix_hint(path: Path) -> str:
    """The remedy sentence, which differs by format."""
    if path.suffix.lower() in PDF_SUFFIXES:
        return ("repair the PDF (export it again with a real text layer), or "
                "convert your resume to .md/.txt and pass that to --resume instead")
    return "check the file has your resume text in it"


def _resolve_path(raw: str | Path, *, role: str, allowed: tuple[str, ...]) -> Path:
    """Validate a path's existence and extension before anything reads it."""
    path = Path(raw).expanduser()
    suffix = path.suffix.lower()

    if suffix not in allowed:
        got = suffix or '(no extension)'
        raise ProfileInputError(
            f"--{role} must be one of {', '.join(allowed)}; got {got} ({path}).\n"
            f"  fix: convert the file, or pass a {'/'.join(allowed)} version instead."
        )
    if not path.exists():
        raise ProfileInputError(f"--{role} file does not exist: {path}")
    if not path.is_file():
        raise ProfileInputError(f"--{role} is not a file: {path}")
    if path.stat().st_size == 0:
        raise ProfileInputError(f"--{role} file is empty: {path}")

    return path


def _import_pdfplumber():
    """Import pdfplumber on demand.

    It's an optional extra rather than a base dependency: it pulls in
    pdfminer.six and Pillow, and it's only reachable when the resume path is
    actually a PDF. A user who never installs it can still run resume mode
    with .md/.txt.
    """
    try:
        import pdfplumber
    except ImportError as exc:
        raise ProfileInputError(
            "Reading a PDF resume needs the optional `pdfplumber` dependency.\n"
            "  install: pip install -e '.[enhanced]'\n"
            "  or:      convert your resume to .md or .txt and pass that to "
            "--resume instead"
        ) from exc
    return pdfplumber


def read_text_file(path: Path) -> str:
    """Read a .md/.txt file as UTF-8."""
    try:
        return path.read_text(encoding='utf-8')
    except UnicodeDecodeError as exc:
        raise ProfileExtractionError(
            check='valid UTF-8',
            path=path,
            problem=f"the file isn't valid UTF-8 text ({exc.reason} at byte {exc.start})",
            fix="re-save the file as UTF-8",
        ) from exc


def read_pdf(path: Path) -> str:
    """Extract text from a PDF with pdfplumber.

    `layout=True` preserves horizontal positioning, which keeps multi-column
    resumes readable more often than the default reading-order extraction —
    though not always, which is what the median-line-length check below is
    for.
    """
    pdfplumber = _import_pdfplumber()
    try:
        with pdfplumber.open(path) as pdf:
            pages = [page.extract_text(layout=True) or '' for page in pdf.pages]
    except Exception as exc:  # pdfminer raises a wide variety here
        raise ProfileExtractionError(
            check='PDF opens and is not encrypted',
            path=path,
            problem=f"{type(exc).__name__}: {exc}",
            fix=("if it's password-protected, save an unprotected copy; otherwise "
                 "convert your resume to .md/.txt and pass that to --resume instead"),
        ) from exc
    return '\n'.join(pages)


def _validate_pdf_text(text: str, path: Path) -> None:
    """PDF-only quality heuristics.

    These catch the two ways a structurally valid PDF still produces unusable
    text: a scanned image (no text layer at all) and a damaged or
    multi-column text layer. Both are wrong occasionally in both directions,
    so each failure names its check and shows what was extracted rather than
    asserting a confident diagnosis.
    """
    tokens = text.split()
    if len(tokens) < MIN_PDF_TOKENS:
        raise ProfileExtractionError(
            check=f'at least {MIN_PDF_TOKENS} words extracted',
            path=path,
            problem=(f"only {len(tokens)} word(s) came out, which usually means the "
                     "PDF is a scan with no text layer (there is no OCR here)"),
            fix=_fix_hint(path),
            extracted=text,
        )

    non_space = [c for c in text if not c.isspace()]
    alpha_ratio = sum(c.isalpha() for c in non_space) / len(non_space)
    if alpha_ratio < MIN_ALPHA_RATIO:
        raise ProfileExtractionError(
            check=f'at least {MIN_ALPHA_RATIO:.0%} of characters are letters',
            path=path,
            problem=(f"only {alpha_ratio:.0%} of the extracted characters are letters, "
                     "which usually means the PDF's text layer is damaged (common "
                     "with some LaTeX and design-tool exports)"),
            fix=_fix_hint(path),
            extracted=text,
        )

    word_counts = [len(line.split()) for line in text.splitlines() if line.strip()]
    if word_counts and statistics.median(word_counts) <= 1:
        raise ProfileExtractionError(
            check='median line length above one word',
            path=path,
            problem=("most extracted lines hold a single word, which usually means a "
                     "multi-column layout was flattened into one word per line"),
            fix=_fix_hint(path),
            extracted=text,
        )


def read_document(path: Path, *, role: str) -> str:
    """Read and validate one profile input. `role` is 'resume' or 'extra'."""
    is_pdf = path.suffix.lower() in PDF_SUFFIXES
    text = read_pdf(path) if is_pdf else read_text_file(path)

    if not text.strip():
        raise ProfileExtractionError(
            check='file has readable content',
            path=path,
            problem="nothing but whitespace came out",
            fix=_fix_hint(path),
            extracted=text,
        )

    if is_pdf:
        _validate_pdf_text(text, path)

    # The length floor applies to the resume only. --extra is supplementary
    # and legitimately short — "interested in compilers and language runtimes"
    # is a useful thing to add and nowhere near 400 characters.
    if role == 'resume' and len(text.strip()) < MIN_PROFILE_CHARS:
        raise ProfileExtractionError(
            check=f'at least {MIN_PROFILE_CHARS} characters extracted',
            path=path,
            problem=(f"only {len(text.strip())} character(s) came out, which is too "
                     "little to be a usable resume"),
            fix=_fix_hint(path),
            extracted=text,
        )

    return text.strip()


def expand_keywords(
    keywords, expansions: dict | None = None
) -> tuple[str, ...]:
    """Expand short/acronym keywords and de-duplicate, preserving order.

    User `expansions` merge over KEYWORD_EXPANSIONS, so a user map can both
    add new terms and override built-in ones. Lookup is case-insensitive on
    the stripped keyword.
    """
    table = dict(KEYWORD_EXPANSIONS)
    for key, value in (expansions or {}).items():
        table[str(key).strip().lower()] = str(value)

    seen: set[str] = set()
    out: list[str] = []
    for raw in keywords or ():
        # `None` gets in via a bare `-` in the YAML list, and str(None) is the
        # perfectly truthy "None" — which would then be embedded as a keyword.
        if raw is None:
            continue
        term = str(raw).strip()
        if not term:
            continue
        expanded = table.get(term.lower(), term)
        if expanded.lower() in seen:
            continue
        seen.add(expanded.lower())
        out.append(expanded)
    return tuple(out)


def build(
    *,
    resume_path: str | Path | None,
    extra_path: str | Path | None,
    keywords,
    expansions: dict | None = None,
    weights: dict | None = None,
) -> Profile:
    """Resolve inputs into a Profile, or raise with a message the user can act on.

    The input rules are applied to the *merged* result of CLI args and config,
    which is why they live here rather than in argparse: `--extra` on its own
    is legal when `enhanced.resume_path` is set in config.
    """
    weights = dict(weights or {'profile': 0.8, 'keyword': 0.2})

    if extra_path and not resume_path:
        raise ProfileInputError(
            "--extra needs a resume to attach to; it can't be the only profile "
            "input.\n"
            "  fix: pass --resume as well (a .pdf, .md or .txt), or drop --extra "
            "to score against your configured relevant_keywords instead."
        )

    expanded = expand_keywords(keywords, expansions)

    if not resume_path:
        if not expanded:
            raise ProfileInputError(
                "Enhanced mode with no --resume scores against "
                "`filters.relevant_keywords`, but that list is empty.\n"
                "  fix: add keywords to the `filters:` block in config.yaml, or "
                "pass --resume."
            )
        # Keyword mode: there is no profile document, so its weight is 0
        # regardless of what config says. Forced here so that no downstream
        # code has to special-case the mode.
        return Profile(
            mode='keyword',
            text='',
            keywords=expanded,
            weights={'profile': 0.0, 'keyword': 1.0},
        )

    resume = _resolve_path(resume_path, role='resume', allowed=RESUME_SUFFIXES)
    resume_text = read_document(resume, role='resume')

    extra = None
    if extra_path:
        extra = _resolve_path(extra_path, role='extra', allowed=EXTRA_SUFFIXES)
        extra_text = read_document(extra, role='extra')
        resume_text = f"{resume_text}\n\n{EXTRA_HEADING}\n\n{extra_text}"

    return Profile(
        mode='resume',
        text=resume_text,
        keywords=expanded,
        weights=weights,
        resume_path=resume,
        extra_path=extra,
    )
