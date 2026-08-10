"""HTML to plain text conversion for job descriptions."""
import pytest

from enhanced.text import description_text, html_to_text


# ── entities and escaped markup ──────────────────────────────────────────

def test_plain_html_is_stripped():
    assert html_to_text('<p>Software Engineering Intern</p>') == 'Software Engineering Intern'


def test_escaped_markup_is_recovered():
    """Greenhouse returns its description HTML-escaped."""
    escaped = '&lt;h2&gt;About the role&lt;/h2&gt;&lt;p&gt;Build things.&lt;/p&gt;'
    assert html_to_text(escaped) == 'About the role\nBuild things.'


def test_unescaped_markup_also_works():
    """Gem returns real HTML from a payload otherwise shaped like Greenhouse's."""
    assert html_to_text('<h2>About the role</h2><p>Build things.</p>') == (
        'About the role\nBuild things.'
    )


def test_entities_inside_text_are_decoded():
    assert html_to_text('<p>Research&nbsp;&amp; Development</p>') == 'Research & Development'


def test_literal_angle_bracket_text_is_not_mangled():
    """Only escaped *markup* is unescaped, so this stays readable either way."""
    assert 'C++' in html_to_text('<p>C++ and Rust</p>')


def test_plain_text_input_passes_through():
    assert html_to_text('Just a plain description.') == 'Just a plain description.'


def test_empty_and_none_input():
    assert html_to_text('') == ''
    assert html_to_text(None) == ''


# ── structure ────────────────────────────────────────────────────────────

def test_list_items_become_bullets():
    """Requirements are almost always a list, and the boundaries are signal."""
    html = '<ul><li>Python</li><li>Distributed systems</li></ul>'
    assert html_to_text(html) == '- Python\n- Distributed systems'


def test_nested_inline_tags_do_not_split_a_sentence():
    html = '<p>We use <strong>Go</strong> and <em>Rust</em> here.</p>'
    assert html_to_text(html) == 'We use Go and Rust here.'


def test_block_tags_separate_lines():
    html = '<div>First</div><div>Second</div>'
    assert html_to_text(html) == 'First\nSecond'


def test_br_breaks_a_line():
    assert html_to_text('One<br>Two') == 'One\nTwo'
    assert html_to_text('One<br/>Two') == 'One\nTwo'


def test_headings_are_kept_as_their_own_line():
    html = '<h3>Requirements</h3><ul><li>3 years experience</li></ul>'
    assert html_to_text(html) == 'Requirements\n- 3 years experience'


def test_empty_list_items_do_not_leave_stray_bullets():
    assert html_to_text('<ul><li></li><li>Real item</li></ul>') == '- Real item'


def test_empty_blocks_do_not_leave_blank_lines():
    html = '<p>One</p><p></p><p></p><p></p><p>Two</p>'
    assert html_to_text(html) == 'One\nTwo'


def test_nesting_does_not_multiply_line_breaks():
    html = '<div><div><ul><li>Only item</li></ul></div></div>'
    assert html_to_text(html) == '- Only item'


def test_whitespace_is_collapsed():
    assert html_to_text('<p>Lots   of\t\tspace</p>') == 'Lots of space'


def test_non_breaking_spaces_become_real_spaces():
    """ATS HTML is full of &nbsp;, which no tokenizer treats as a word break."""
    assert html_to_text('<p>Senior&nbsp;&nbsp;Engineer</p>') == 'Senior Engineer'


# ── noise ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize('tag', ['script', 'style', 'noscript'])
def test_non_content_tags_are_dropped_entirely(tag):
    html = f'<p>Real content</p><{tag}>never {tag} text</{tag}>'
    result = html_to_text(html)
    assert result == 'Real content'


def test_malformed_html_still_yields_text():
    html = '<p>Unclosed paragraph <ul><li>item<li>another</p></div>'
    result = html_to_text(html)
    assert 'Unclosed paragraph' in result
    assert 'item' in result and 'another' in result


def test_boilerplate_is_preserved():
    """Deciding what's relevant is the scorer's job, not the parser's."""
    html = '<p>Build compilers.</p><p>We are an equal opportunity employer.</p>'
    assert 'equal opportunity employer' in html_to_text(html)


# ── realistic payloads ───────────────────────────────────────────────────

def test_greenhouse_shaped_description():
    raw = (
        '&lt;h2&gt;&lt;strong&gt;Who we are&lt;/strong&gt;&lt;/h2&gt;\n'
        '&lt;p&gt;&lt;span style=&quot;font-size:11pt&quot;&gt;We build payments '
        'infrastructure.&lt;/span&gt;&lt;/p&gt;\n'
        '&lt;h3&gt;What you&amp;#39;ll do&lt;/h3&gt;\n'
        '&lt;ul&gt;&lt;li&gt;Write Go&lt;/li&gt;&lt;li&gt;Review code&lt;/li&gt;&lt;/ul&gt;'
    )
    result = html_to_text(raw)
    assert result.startswith('Who we are')
    assert 'We build payments infrastructure.' in result
    assert '- Write Go' in result and '- Review code' in result
    assert '<' not in result and 'font-size' not in result


def test_gem_shaped_description():
    raw = (
        '<h2>Role Details</h2><ul><li class=""><strong>Location:</strong> '
        'San Francisco, 3 days per week.&nbsp;</li>'
        '<li class=""><strong>Compensation:</strong> $190,000–$260,000</li></ul>'
    )
    result = html_to_text(raw)
    assert result.startswith('Role Details')
    assert '- Location: San Francisco, 3 days per week.' in result
    assert '$190,000–$260,000' in result


# ── description_text() ───────────────────────────────────────────────────

def test_description_text_reads_the_posting_field():
    posting = {'title': 'Intern', 'description_html': '<p>Build things.</p>'}
    assert description_text(posting) == 'Build things.'


def test_description_text_when_the_posting_has_none():
    assert description_text({'title': 'Intern'}) == ''
    assert description_text({'title': 'Intern', 'description_html': None}) == ''
