"""Tests for filters.py — intern detection, exclusions, scoring, locations.

All pure functions, no network. If you change filter behavior, add the title
you expect to be kept or dropped here.
"""
import pytest

import filters


# ── Intern detection ──────────────────────────────────────────────────────

@pytest.mark.parametrize("title", [
    "Software Engineer Intern",
    "Software Engineering Interns",
    "2026 Summer Internship",
    "Co-op Software Engineer",
    "Co-Op Engineer",
    "Coop Engineer",
    "Co op Engineer",
    "New Grad Software Engineer",
    "New Graduate Engineer",
    "Undergraduate Researcher",
    "Summer Associate",
    "Student Software Developer",
])
def test_intern_titles_match(title):
    assert filters.is_intern_role(title)


@pytest.mark.parametrize("title", [
    # The whole reason detection is word-boundary based: these share the
    # "intern" stem but are not intern roles.
    "International Sales Analyst",
    "Internal Audit Associate",
    "Internet Systems Engineer",
    "Internalization Engineer",
    "Software Engineer",
    "",
])
def test_non_intern_titles_do_not_match(title):
    assert not filters.is_intern_role(title)


def test_intern_detected_from_employment_type_not_just_title():
    assert filters.is_intern_role("Software Engineer", employment_type="Intern")
    assert filters.is_intern_role("Software Engineer", commitment="Internship")


# ── Title exclusions ──────────────────────────────────────────────────────

@pytest.mark.parametrize("title", [
    "Senior Software Engineer Intern",
    "Staff Engineer Intern",
    "Principal Engineer Intern",
    "Engineering Manager Intern",
    "Director of Engineering Intern",
    "VP Engineering Intern",
    "Head of Product Intern",
])
def test_seniority_titles_excluded_by_default(title):
    assert filters.is_excluded(title)


@pytest.mark.parametrize("title", [
    # Regression tests for the substring-matching bug: each of these contains
    # an excluded term as a *substring* but not as a whole word.
    "Salesforce Engineering Intern",        # 'sales' inside 'Salesforce'
    "Leadership Development Intern",        # 'lead' inside 'Leadership'
    "Managerial Economics Intern",          # 'manager' inside 'Managerial'
    "Directory Services Intern",            # 'director' inside 'Directory'
    "Senioritis Research Intern",           # 'senior' inside 'Senioritis'
])
def test_substring_matches_are_not_excluded(title):
    assert not filters.is_excluded(title)


def test_exclusions_are_case_insensitive():
    assert filters.is_excluded("SENIOR ENGINEER INTERN")
    assert filters.is_excluded("senior engineer intern")


def test_exclusion_terms_are_configurable():
    assert not filters.is_excluded("Marketing Intern")
    assert filters.is_excluded("Marketing Intern", ["marketing"])


def test_empty_exclusion_list_excludes_nothing():
    assert not filters.is_excluded("Senior Director Intern", [])


def test_exclusion_terms_with_regex_chars_are_escaped():
    # Terms are re.escape'd, so a user can write plain strings without
    # accidentally writing a pattern.
    assert filters.is_excluded("C++ Intern", ["c++"])
    assert not filters.is_excluded("C Intern", ["c++"])
    assert not filters.is_excluded("Software Intern", ["."])


@pytest.mark.parametrize("term,title,expected", [
    # Terms whose first/last character isn't a word character need
    # lookarounds rather than \b, or they never match at all.
    ("c++", "C++ Systems Intern", True),
    ("c++", "Intern, C++", True),
    ("c++", "ABC++ Intern", False),
    ("c#", "C# Developer Intern", True),
    (".net", "Intern - .NET Platform", True),
    (".net", "Intern - ASP.NET", False),
    ("low-latency", "Low-Latency Trading Intern", True),
    ("full stack", "Full Stack Engineering Intern", True),
    ("full stack", "Fullstack Engineering Intern", False),
])
def test_terms_with_non_word_edges_match_correctly(term, title, expected):
    assert filters.is_excluded(title, [term]) is expected


# ── Relevance scoring ─────────────────────────────────────────────────────

def test_score_counts_distinct_keywords():
    kw = ["software", "engineering"]
    assert filters.relevance_score("Software Engineering Intern", kw) == 2
    assert filters.relevance_score("Software Intern", kw) == 1
    assert filters.relevance_score("Marketing Intern", kw) == 0


def test_repeated_keyword_counts_once():
    kw = ["data"]
    assert filters.relevance_score("Data Data Data Intern", kw) == 1


def test_score_is_word_boundary_based():
    # 'ai' must not fire on 'Email'; 'sre' must not fire on 'Fresher'.
    assert filters.relevance_score("Email Marketing Intern", ["ai"]) == 0
    assert filters.relevance_score("AI Research Intern", ["ai"]) == 1
    assert filters.relevance_score("Fresher Program Intern", ["sre"]) == 0


def test_score_handles_hyphenated_keywords():
    assert filters.relevance_score("Low-Latency Systems Intern", ["low-latency"]) == 1


def test_empty_keyword_list_scores_zero():
    assert filters.relevance_score("Software Engineering Intern", []) == 0


# ── Location matching ─────────────────────────────────────────────────────

def test_empty_locations_filter_matches_everything():
    assert filters.matches_location("Anywhere", [])
    assert filters.matches_location("", [])


def test_locations_filter_is_case_insensitive_substring():
    assert filters.matches_location("Remote - US", ["remote"])
    assert filters.matches_location("New York, NY", ["new york"])
    assert not filters.matches_location("Austin, TX", ["remote"])


@pytest.mark.parametrize("location", [
    "San Francisco, CA",
    "Austin, TX",
    "New York, New York",
    "Seattle, Washington",
    "United States",
    "Remote, USA",
])
def test_us_locations_kept(location):
    assert filters.is_us_or_remote_or_ambiguous(location)


@pytest.mark.parametrize("location", [
    "Sydney, Australia",
    "Toronto, ON",
    "Dublin, Ireland",
    "Bengaluru, India",
    "London",
    "Vancouver, BC",
])
def test_non_us_locations_dropped(location):
    assert not filters.is_us_or_remote_or_ambiguous(location)


@pytest.mark.parametrize("location", ["", "Remote", "In-Office", "Hybrid"])
def test_ambiguous_locations_kept(location):
    # A location with no country signal is more useful shown than dropped.
    assert filters.is_us_or_remote_or_ambiguous(location)


# ── Config resolution ─────────────────────────────────────────────────────

def test_resolve_filters_defaults_when_no_config():
    r = filters.resolve_filters(None)
    assert r['exclude_title_terms'] == filters.DEFAULT_EXCLUDE_TITLE_TERMS
    assert r['relevant_keywords'] == filters.DEFAULT_RELEVANT_KEYWORDS
    assert r['locations_filter'] == []
    assert r['us_locations_only'] is False


def test_resolve_filters_partial_override_keeps_other_defaults():
    r = filters.resolve_filters({'us_locations_only': True})
    assert r['us_locations_only'] is True
    assert r['relevant_keywords'] == filters.DEFAULT_RELEVANT_KEYWORDS


def test_us_locations_only_defaults_off():
    # This project is not US-only; the geo lists are opt-in.
    assert filters.DEFAULT_US_LOCATIONS_ONLY is False


# ── End-to-end filter_postings ────────────────────────────────────────────

def _posting(title, location="", **kw):
    return {'title': title, 'location': location, **kw}


def test_filter_postings_applies_all_checks():
    postings = [
        _posting("Software Engineering Intern", "Austin, TX"),
        _posting("Senior Software Engineer Intern", "Austin, TX"),  # excluded
        _posting("Staff Engineer", "Austin, TX"),                   # not intern
        _posting("International Business Analyst", "Austin, TX"),   # not intern
    ]
    out = filters.filter_postings(postings)
    assert [p['title'] for p in out] == ["Software Engineering Intern"]


def test_filter_postings_annotates_relevance_score():
    out = filters.filter_postings(
        [_posting("Software Engineering Intern")],
        {'relevant_keywords': ['software', 'engineering']},
    )
    assert out[0]['relevance_score'] == 2


def test_filter_postings_does_not_mutate_input():
    original = _posting("Software Engineering Intern")
    filters.filter_postings([original])
    assert 'relevance_score' not in original


def test_us_locations_only_off_by_default_keeps_non_us():
    postings = [_posting("Software Engineering Intern", "Toronto, ON")]
    assert len(filters.filter_postings(postings)) == 1
    assert len(filters.filter_postings(postings, {'us_locations_only': True})) == 0


def test_locations_filter_applied():
    postings = [
        _posting("Software Engineering Intern", "Remote - US"),
        _posting("Software Engineering Intern", "Austin, TX"),
    ]
    out = filters.filter_postings(postings, {'locations_filter': ['remote']})
    assert [p['location'] for p in out] == ["Remote - US"]
