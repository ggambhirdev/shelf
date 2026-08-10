"""Profile inputs: CLI validation, file readers, and extraction quality checks.

The PDF tests build real PDFs rather than mocking pdfplumber — a mock would
happily "extract" whatever we told it to and would never have caught the
layout and encoding failures these checks exist for.
"""
import importlib.util
import sys

import pytest

import main
from enhanced import profile as profile_mod
from enhanced.profile import ProfileExtractionError, ProfileInputError

requires_pdfplumber = pytest.mark.skipif(
    importlib.util.find_spec('pdfplumber') is None,
    reason="pdfplumber not installed (optional [enhanced] extra)",
)

RESUME_LINES = [
    "Jane Doe - Computer Science, University of Wisconsin-Madison",
    "Email jane@example.edu - github.com/janedoe",
    "",
    "EXPERIENCE",
    "Systems Engineering Intern, Example Corp, Summer 2025",
    "Built a distributed job scheduler in Go handling 40k tasks per hour.",
    "Reduced tail latency by 60 percent by rewriting the storage layer.",
    "Wrote integration tests and a load harness used across the team.",
    "",
    "PROJECTS",
    "Toy compiler targeting RISC-V, written in Rust with a custom backend.",
    "Distributed key value store with Raft consensus and snapshot recovery.",
    "",
    "SKILLS",
    "Go, Rust, Python, C, Kubernetes, PostgreSQL, gRPC, Linux kernel tracing",
]


def _make_pdf(path, lines, leading=14):
    """Write a minimal single-page PDF containing `lines` of Helvetica text.

    Hand-built rather than pulled from a fixture binary so the failure cases
    below can be described in the test that uses them.
    """
    def esc(text):
        return text.replace('\\', r'\\').replace('(', r'\(').replace(')', r'\)')

    stream = ["BT", "/F1 10 Tf", "72 720 Td", f"{leading} TL"]
    for line in lines:
        stream.append(f"({esc(line)}) Tj")
        stream.append("T*")
    stream.append("ET")
    content = "\n".join(stream).encode('latin-1')

    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>",
        b"<< /Length " + str(len(content)).encode() + b" >>\nstream\n" + content + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]

    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"

    xref_offset = len(out)
    out += f"xref\n0 {len(objects) + 1}\n".encode()
    out += b"0000000000 65535 f \n"
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode()
    out += (
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
        f"startxref\n{xref_offset}\n%%EOF\n"
    ).encode()

    path.write_bytes(bytes(out))
    return path


def _resume_md(tmp_path, name='resume.md'):
    path = tmp_path / name
    path.write_text("\n".join(RESUME_LINES), encoding='utf-8')
    return path


# ── CLI flag validation (main.parse_args) ────────────────────────────────

def _parse(monkeypatch, argv):
    monkeypatch.setattr(sys, 'argv', ['main.py'] + argv)
    return main.parse_args()


@pytest.mark.parametrize('argv', [
    [],
    ['--enhanced'],
    ['-e'],
    ['-e', '--resume', 'r.pdf'],
    ['-e', '--resume', 'r.pdf', '--extra', 'notes.md'],
    # Legal at the arg layer: config may supply resume_path, so the
    # extra-needs-a-resume rule is enforced against the merged result later.
    ['-e', '--extra', 'notes.md'],
])
def test_accepted_flag_combinations(monkeypatch, argv):
    args = _parse(monkeypatch, argv)
    assert args.enhanced == ('-e' in argv or '--enhanced' in argv)


@pytest.mark.parametrize('argv', [
    ['--resume', 'r.pdf'],
    ['--extra', 'notes.md'],
    ['--resume', 'r.pdf', '--extra', 'notes.md'],
])
def test_profile_flags_require_enhanced(monkeypatch, argv):
    with pytest.raises(SystemExit):
        _parse(monkeypatch, argv)


def test_default_run_leaves_enhanced_off(monkeypatch):
    args = _parse(monkeypatch, [])
    assert args.enhanced is False
    assert args.resume is None and args.extra is None


# ── build(): input combinations ──────────────────────────────────────────

def test_extra_without_resume_rejected(tmp_path):
    extra = tmp_path / 'notes.md'
    extra.write_text('interested in compilers', encoding='utf-8')
    with pytest.raises(ProfileInputError) as exc:
        profile_mod.build(resume_path=None, extra_path=extra, keywords=['systems'])
    assert '--extra' in str(exc.value)


def test_keyword_mode_when_no_resume():
    prof = profile_mod.build(
        resume_path=None, extra_path=None, keywords=['distributed', 'systems']
    )
    assert prof.mode == 'keyword'
    assert prof.uses_resume is False
    assert prof.text == ''
    assert prof.keywords == ('distributed', 'systems')


def test_keyword_mode_forces_weights_regardless_of_config():
    prof = profile_mod.build(
        resume_path=None,
        extra_path=None,
        keywords=['systems'],
        weights={'profile': 0.8, 'keyword': 0.2},
    )
    assert prof.weights == {'profile': 0.0, 'keyword': 1.0}


def test_keyword_mode_with_no_keywords_rejected():
    with pytest.raises(ProfileInputError) as exc:
        profile_mod.build(resume_path=None, extra_path=None, keywords=[])
    assert 'relevant_keywords' in str(exc.value)


def test_resume_mode_keeps_configured_weights(tmp_path):
    prof = profile_mod.build(
        resume_path=_resume_md(tmp_path),
        extra_path=None,
        keywords=['systems'],
        weights={'profile': 0.8, 'keyword': 0.2},
    )
    assert prof.mode == 'resume'
    assert prof.uses_resume is True
    assert prof.weights == {'profile': 0.8, 'keyword': 0.2}
    assert 'distributed job scheduler' in prof.text


def test_extra_is_appended_under_a_heading(tmp_path):
    extra = tmp_path / 'notes.md'
    extra.write_text('Interested in compilers and language runtimes.', encoding='utf-8')
    prof = profile_mod.build(
        resume_path=_resume_md(tmp_path), extra_path=extra, keywords=['systems']
    )
    assert profile_mod.EXTRA_HEADING in prof.text
    assert prof.text.index('Jane Doe') < prof.text.index(profile_mod.EXTRA_HEADING)
    assert prof.text.endswith('Interested in compilers and language runtimes.')
    assert prof.extra_path == extra


def test_short_extra_is_allowed(tmp_path):
    """--extra is supplementary; the resume length floor must not apply to it."""
    extra = tmp_path / 'notes.txt'
    extra.write_text('compilers', encoding='utf-8')
    prof = profile_mod.build(
        resume_path=_resume_md(tmp_path), extra_path=extra, keywords=['systems']
    )
    assert prof.text.endswith('compilers')


# ── build(): path and extension validation ───────────────────────────────

def test_unsupported_resume_extension_named_in_error(tmp_path):
    bad = tmp_path / 'resume.docx'
    bad.write_text('x', encoding='utf-8')
    with pytest.raises(ProfileInputError) as exc:
        profile_mod.build(resume_path=bad, extra_path=None, keywords=['systems'])
    message = str(exc.value)
    assert '.docx' in message and '.pdf' in message


def test_pdf_extra_rejected(tmp_path):
    """--extra takes text only, even though --resume takes PDFs."""
    extra = tmp_path / 'notes.pdf'
    extra.write_text('x', encoding='utf-8')
    with pytest.raises(ProfileInputError) as exc:
        profile_mod.build(
            resume_path=_resume_md(tmp_path), extra_path=extra, keywords=['systems']
        )
    assert '.md' in str(exc.value)


def test_missing_resume_file(tmp_path):
    with pytest.raises(ProfileInputError) as exc:
        profile_mod.build(
            resume_path=tmp_path / 'nope.md', extra_path=None, keywords=['systems']
        )
    assert 'does not exist' in str(exc.value)


def test_empty_resume_file(tmp_path):
    empty = tmp_path / 'resume.md'
    empty.write_text('', encoding='utf-8')
    with pytest.raises(ProfileInputError) as exc:
        profile_mod.build(resume_path=empty, extra_path=None, keywords=['systems'])
    assert 'empty' in str(exc.value)


def test_whitespace_only_resume(tmp_path):
    blank = tmp_path / 'resume.md'
    blank.write_text('   \n\n\t\n', encoding='utf-8')
    with pytest.raises(ProfileExtractionError) as exc:
        profile_mod.build(resume_path=blank, extra_path=None, keywords=['systems'])
    assert exc.value.check == 'file has readable content'


def test_short_resume_hits_the_character_floor(tmp_path):
    short = tmp_path / 'resume.md'
    short.write_text('Jane Doe. Systems engineer. Wants an internship.', encoding='utf-8')
    with pytest.raises(ProfileExtractionError) as exc:
        profile_mod.build(resume_path=short, extra_path=None, keywords=['systems'])
    assert str(profile_mod.MIN_PROFILE_CHARS) in exc.value.check


def test_non_utf8_resume(tmp_path):
    path = tmp_path / 'resume.txt'
    path.write_bytes(b'Jane Doe \xff\xfe not valid utf-8 ' + b'x' * 500)
    with pytest.raises(ProfileExtractionError) as exc:
        profile_mod.build(resume_path=path, extra_path=None, keywords=['systems'])
    assert exc.value.check == 'valid UTF-8'


# ── PDF extraction and its quality checks ────────────────────────────────

@requires_pdfplumber
def test_good_pdf_resume_is_accepted(tmp_path):
    pdf = _make_pdf(tmp_path / 'resume.pdf', RESUME_LINES)
    prof = profile_mod.build(resume_path=pdf, extra_path=None, keywords=['systems'])
    assert prof.mode == 'resume'
    assert 'Jane Doe' in prof.text
    assert 'RISC-V' in prof.text


@requires_pdfplumber
def test_scanned_pdf_reports_the_word_count_check(tmp_path):
    """A PDF with no real text layer extracts to almost nothing."""
    pdf = _make_pdf(tmp_path / 'scan.pdf', ['Jane Doe'])
    with pytest.raises(ProfileExtractionError) as exc:
        profile_mod.build(resume_path=pdf, extra_path=None, keywords=['systems'])
    assert str(profile_mod.MIN_PDF_TOKENS) in exc.value.check
    assert 'no text layer' in exc.value.problem


@requires_pdfplumber
def test_damaged_text_layer_reports_the_alpha_ratio_check(tmp_path):
    lines = ["1234 5678 9012 3456 7890" for _ in range(15)]
    pdf = _make_pdf(tmp_path / 'damaged.pdf', lines)
    with pytest.raises(ProfileExtractionError) as exc:
        profile_mod.build(resume_path=pdf, extra_path=None, keywords=['systems'])
    assert 'letters' in exc.value.check


@requires_pdfplumber
def test_one_word_per_line_reports_the_layout_check(tmp_path):
    lines = [f"word{n}" for n in range(60)]
    pdf = _make_pdf(tmp_path / 'columns.pdf', lines, leading=11)
    with pytest.raises(ProfileExtractionError) as exc:
        profile_mod.build(resume_path=pdf, extra_path=None, keywords=['systems'])
    assert exc.value.check == 'median line length above one word'


@requires_pdfplumber
def test_extraction_error_shows_what_it_got(tmp_path):
    pdf = _make_pdf(tmp_path / 'scan.pdf', ['Jane Doe'])
    with pytest.raises(ProfileExtractionError) as exc:
        profile_mod.build(resume_path=pdf, extra_path=None, keywords=['systems'])
    message = str(exc.value)
    assert 'Jane Doe' in message                 # the preview
    assert 'scan.pdf' in message                 # which file
    assert 'convert your resume to .md/.txt' in message   # the way out


def test_corrupt_pdf_reports_the_open_check(tmp_path):
    pytest.importorskip('pdfplumber')
    bad = tmp_path / 'resume.pdf'
    bad.write_bytes(b'%PDF-1.4\nnot actually a pdf\n')
    with pytest.raises(ProfileExtractionError) as exc:
        profile_mod.build(resume_path=bad, extra_path=None, keywords=['systems'])
    assert 'PDF opens' in exc.value.check


def test_pdf_without_pdfplumber_installed(monkeypatch, tmp_path):
    """The .md/.txt path must still work when the optional extra is absent."""
    monkeypatch.setitem(sys.modules, 'pdfplumber', None)
    pdf = tmp_path / 'resume.pdf'
    pdf.write_bytes(b'%PDF-1.4\n')

    with pytest.raises(ProfileInputError) as exc:
        profile_mod.build(resume_path=pdf, extra_path=None, keywords=['systems'])
    message = str(exc.value)
    assert "pip install -e '.[enhanced]'" in message
    assert '--resume' in message

    # ...and the text path is unaffected by pdfplumber being missing.
    prof = profile_mod.build(
        resume_path=_resume_md(tmp_path), extra_path=None, keywords=['systems']
    )
    assert prof.mode == 'resume'


# ── keyword expansion ────────────────────────────────────────────────────

def test_builtin_acronyms_expand():
    assert profile_mod.expand_keywords(['ai', 'sre']) == (
        'artificial intelligence', 'site reliability engineering',
    )


def test_unlisted_keywords_pass_through():
    assert profile_mod.expand_keywords(['distributed', 'kernel']) == (
        'distributed', 'kernel',
    )


def test_expansion_is_case_insensitive():
    assert profile_mod.expand_keywords(['AI']) == ('artificial intelligence',)


def test_user_expansions_override_builtins():
    expanded = profile_mod.expand_keywords(
        ['ai'], {'ai': 'applied inference'}
    )
    assert expanded == ('applied inference',)


def test_user_expansions_add_new_terms():
    expanded = profile_mod.expand_keywords(
        ['fpga'], {'fpga': 'field programmable gate arrays'}
    )
    assert expanded == ('field programmable gate arrays',)


def test_expansion_dedupes_collisions_preserving_order():
    """`ai` expands onto a term already in the list; embed it once."""
    expanded = profile_mod.expand_keywords(
        ['systems', 'ai', 'artificial intelligence', 'storage']
    )
    assert expanded == ('systems', 'artificial intelligence', 'storage')


def test_blank_keywords_dropped():
    assert profile_mod.expand_keywords(['  ', '', 'systems', None]) == ('systems',)


def test_expansion_applied_through_build():
    prof = profile_mod.build(
        resume_path=None, extra_path=None, keywords=['ml', 'infrastructure']
    )
    assert prof.keywords == ('machine learning', 'infrastructure')
