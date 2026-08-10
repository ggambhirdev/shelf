"""Inline job-description capture in the scrapers that get it for free.

Payload shapes here mirror what the live APIs actually return, including the
differences that matter: Greenhouse escapes its HTML, Gem doesn't, and Lever
splits one description across three fields.
"""
import pytest
import requests

import main
from scrapers import ashby, gem, greenhouse, lever

INTERN = 'Software Engineering Intern'
SENIOR = 'Senior Staff Engineer'


class FakeResp:
    def __init__(self, payload, status_code=200):
        self.status_code = status_code
        self._payload = payload

    def json(self):
        return self._payload


@pytest.fixture
def http(monkeypatch):
    """Serve one canned payload to whichever scraper asks."""
    box = {}

    def fake_get(*args, **kwargs):
        return FakeResp(box['payload'])

    monkeypatch.setattr(requests, 'get', fake_get)
    return box


def keep_all(posting):
    return True


def keep_none(posting):
    return False


# ── per-ATS extraction ───────────────────────────────────────────────────

def test_greenhouse_captures_escaped_content(http):
    http['payload'] = {'jobs': [{
        'title': INTERN,
        'absolute_url': 'https://boards.greenhouse.io/acme/jobs/1',
        'location': {'name': 'Austin, TX'},
        'content': '&lt;p&gt;Build things.&lt;/p&gt;',
    }]}
    posting = greenhouse.fetch({'name': 'Acme', 'slug': 'acme'},
                               want_description=keep_all)[0]
    assert posting['description_html'] == '&lt;p&gt;Build things.&lt;/p&gt;'


def test_ashby_captures_description_html(http):
    http['payload'] = {'jobs': [{
        'title': INTERN,
        'jobUrl': 'https://jobs.ashbyhq.com/acme/1',
        'location': 'Remote',
        'descriptionHtml': '<p>Build things.</p>',
        'descriptionPlain': 'Build things.',
    }]}
    posting = ashby.fetch({'name': 'Acme', 'slug': 'acme'},
                          want_description=keep_all)[0]
    assert posting['description_html'] == '<p>Build things.</p>'


def test_gem_captures_content(http):
    http['payload'] = [{
        'title': INTERN,
        'absolute_url': 'https://jobs.gem.com/acme/1',
        'location': {'name': 'NYC'},
        'content': '<h2>Role Details</h2>',
    }]
    posting = gem.fetch({'name': 'Acme', 'slug': 'acme'},
                        want_description=keep_all)[0]
    assert posting['description_html'] == '<h2>Role Details</h2>'


def test_lever_stitches_all_three_fields(http):
    """descriptionPlain alone would drop the requirements — the part that
    actually gets matched against a resume."""
    http['payload'] = [{
        'text': INTERN,
        'hostedUrl': 'https://jobs.lever.co/acme/1',
        'categories': {'location': 'Chicago', 'commitment': 'Intern'},
        'description': '<div>We are a trading firm.</div>',
        'descriptionPlain': 'We are a trading firm.',
        'lists': [
            {'text': "What you'll do", 'content': '<li>Build models</li>'},
            {'text': 'Requirements', 'content': '<li>Know Python</li>'},
        ],
        'additional': '<p>Benefits and legal boilerplate.</p>',
    }]
    posting = lever.fetch({'name': 'Acme', 'slug': 'acme'},
                          want_description=keep_all)[0]
    captured = posting['description_html']

    assert 'We are a trading firm.' in captured
    assert 'Build models' in captured        # from lists
    assert 'Know Python' in captured         # from lists
    assert 'Benefits and legal' in captured  # from additional
    assert "What you'll do" in captured      # the section heading


def test_lever_escapes_section_headings(http):
    http['payload'] = [{
        'text': INTERN,
        'hostedUrl': 'https://jobs.lever.co/acme/1',
        'categories': {},
        'description': '',
        'lists': [{'text': 'R&D <you>', 'content': '<li>Research</li>'}],
        'additional': '',
    }]
    posting = lever.fetch({'name': 'Acme', 'slug': 'acme'},
                          want_description=keep_all)[0]
    assert 'R&amp;D &lt;you&gt;' in posting['description_html']


def test_lever_with_no_lists_or_additional(http):
    http['payload'] = [{
        'text': INTERN,
        'hostedUrl': 'https://jobs.lever.co/acme/1',
        'categories': {},
        'description': '<div>Short and sweet.</div>',
    }]
    posting = lever.fetch({'name': 'Acme', 'slug': 'acme'},
                          want_description=keep_all)[0]
    assert posting['description_html'] == '<div>Short and sweet.</div>'


# ── gating ───────────────────────────────────────────────────────────────

ALL_SCRAPERS = [
    (greenhouse, {'jobs': [{'title': INTERN, 'absolute_url': 'u',
                            'location': {'name': 'X'}, 'content': '<p>c</p>'}]}),
    (ashby, {'jobs': [{'title': INTERN, 'jobUrl': 'u', 'location': 'X',
                       'descriptionHtml': '<p>c</p>'}]}),
    (gem, [{'title': INTERN, 'absolute_url': 'u', 'location': {'name': 'X'},
            'content': '<p>c</p>'}]),
    (lever, [{'text': INTERN, 'hostedUrl': 'u', 'categories': {},
              'description': '<p>c</p>'}]),
]


@pytest.mark.parametrize('module,payload', ALL_SCRAPERS,
                         ids=lambda v: getattr(v, '__name__', ''))
def test_no_predicate_means_no_description(http, module, payload):
    """A default run must not carry descriptions around at all."""
    http['payload'] = payload
    posting = module.fetch({'name': 'Acme', 'slug': 'acme'})[0]
    assert 'description_html' not in posting


@pytest.mark.parametrize('module,payload', ALL_SCRAPERS,
                         ids=lambda v: getattr(v, '__name__', ''))
def test_predicate_returning_false_skips_the_description(http, module, payload):
    http['payload'] = payload
    posting = module.fetch({'name': 'Acme', 'slug': 'acme'},
                           want_description=keep_none)[0]
    assert 'description_html' not in posting


@pytest.mark.parametrize('module,payload', ALL_SCRAPERS,
                         ids=lambda v: getattr(v, '__name__', ''))
def test_normalized_shape_is_unchanged_by_the_new_argument(http, module, payload):
    """Adding the predicate must not disturb the fields everything else uses."""
    http['payload'] = payload
    plain = module.fetch({'name': 'Acme', 'slug': 'acme'})[0]
    described = module.fetch({'name': 'Acme', 'slug': 'acme'},
                             want_description=keep_all)[0]
    assert {k: v for k, v in described.items() if k != 'description_html'} == plain


def test_empty_description_is_not_attached(http):
    http['payload'] = {'jobs': [{'title': INTERN, 'absolute_url': 'u',
                                 'location': {'name': 'X'}, 'content': '   '}]}
    posting = greenhouse.fetch({'name': 'Acme', 'slug': 'acme'},
                               want_description=keep_all)[0]
    assert 'description_html' not in posting


# ── the predicate main.py actually passes ────────────────────────────────

def test_wants_description_keeps_intern_roles():
    assert main.wants_description({'title': INTERN})
    assert main.wants_description({'title': 'Co-op Software Developer'})
    assert main.wants_description({'title': 'New Grad Engineer'})


def test_wants_description_skips_everything_else():
    assert not main.wants_description({'title': SENIOR})
    assert not main.wants_description({'title': 'International Sales Manager'})


def test_wants_description_reads_commitment_and_employment_type():
    assert main.wants_description({'title': 'Engineer', 'commitment': 'Internship'})
    assert main.wants_description({'title': 'Engineer', 'employment_type': 'Intern'})


def test_wants_description_tolerates_missing_keys():
    assert not main.wants_description({})


def test_only_free_description_ats_get_the_predicate():
    """The other four need a request per posting, so they're handled later."""
    assert main.INLINE_DESCRIPTION_ATS == {'greenhouse', 'lever', 'ashby', 'gem'}
    assert main.INLINE_DESCRIPTION_ATS < set(main.ATS_SCRAPERS)
