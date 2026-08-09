"""Validate the real companies.yaml, and the validator itself.

The data file is the most-edited thing in this repo and the part most likely
to be changed by someone who doesn't run the pipeline, so it gets checked in
CI on every PR.
"""
from pathlib import Path

import pytest
import yaml

# `scripts/` is put on sys.path by tests/conftest.py.
import validate_companies as vc

REPO_ROOT = Path(__file__).resolve().parent.parent
COMPANIES_PATH = REPO_ROOT / 'companies.yaml'


@pytest.fixture(scope="module")
def companies():
    return yaml.safe_load(COMPANIES_PATH.read_text())


# ── The real data file ────────────────────────────────────────────────────

def test_companies_yaml_parses(companies):
    assert isinstance(companies, list)
    assert len(companies) > 0


def test_companies_yaml_has_no_errors(companies):
    errors, _ = vc.validate(companies)
    assert errors == [], "companies.yaml validation failed:\n  " + "\n  ".join(errors)


def test_every_entry_has_name_and_ats(companies):
    for c in companies:
        assert c.get('name'), f"entry missing name: {c}"
        assert c.get('ats'), f"{c['name']} missing ats"


def test_scrapable_entries_resolve_to_a_registered_scraper(companies):
    """Every entry main.py will actually run must have a scraper registered."""
    import main
    for c in companies:
        if c.get('ats') in main.ATS_SCRAPERS:
            assert callable(main.ATS_SCRAPERS[c['ats']])


# ── The validator ─────────────────────────────────────────────────────────

def test_rejects_non_list():
    errors, _ = vc.validate({'name': 'Cloudflare'})
    assert errors and 'must be a list' in errors[0]


def test_rejects_missing_slug_for_slug_ats():
    errors, _ = vc.validate([{'name': 'X', 'ats': 'greenhouse'}])
    assert any('requires a non-empty `slug`' in e for e in errors)


def test_rejects_unknown_ats():
    errors, _ = vc.validate([{'name': 'X', 'ats': 'icims', 'slug': 'x'}])
    assert any('unknown ats' in e for e in errors)


def test_rejects_incomplete_workday_block():
    errors, _ = vc.validate([
        {'name': 'X', 'ats': 'workday', 'workday': {'tenant': 'x', 'dc': 'wd5'}}
    ])
    assert any('missing required key `site`' in e for e in errors)


def test_accepts_complete_nested_blocks():
    errors, _ = vc.validate([
        {'name': 'A', 'ats': 'workday',
         'workday': {'tenant': 'a', 'dc': 'wd5', 'site': 'S'}},
        {'name': 'B', 'ats': 'eightfold',
         'eightfold': {'tenant': 'b', 'domain': 'b.com'}},
        {'name': 'C', 'ats': 'phenom', 'phenom': {'host': 'careers.c.com'}},
    ])
    assert errors == []


def test_rejects_duplicate_slug_within_same_ats():
    errors, _ = vc.validate([
        {'name': 'A', 'ats': 'greenhouse', 'slug': 'dup'},
        {'name': 'B', 'ats': 'greenhouse', 'slug': 'dup'},
    ])
    assert any('duplicate greenhouse slug' in e for e in errors)


def test_same_slug_on_different_ats_is_fine():
    errors, _ = vc.validate([
        {'name': 'A', 'ats': 'greenhouse', 'slug': 'same'},
        {'name': 'B', 'ats': 'lever', 'slug': 'same'},
    ])
    assert errors == []


def test_direct_requires_url():
    errors, _ = vc.validate([{'name': 'X', 'ats': 'direct'}])
    assert any('requires a `url`' in e for e in errors)
    errors, _ = vc.validate([{'name': 'X', 'ats': 'direct', 'url': 'https://x.com'}])
    assert errors == []


def test_duplicate_names_are_warnings_not_errors():
    # A company can legitimately run two boards (e.g. a separate university
    # board), so this must not block a PR.
    errors, warnings = vc.validate([
        {'name': 'DRW', 'ats': 'greenhouse', 'slug': 'drw'},
        {'name': 'DRW', 'ats': 'greenhouse', 'slug': 'drweng'},
    ])
    assert errors == []
    assert any("appears 2 times" in w for w in warnings)


def test_smartrecruiters_case_collision_is_an_error():
    # SmartRecruiters slugs are case-insensitive, so these hit one board.
    errors, _ = vc.validate([
        {'name': 'A', 'ats': 'smartrecruiters', 'slug': 'Visa'},
        {'name': 'B', 'ats': 'smartrecruiters', 'slug': 'visa'},
    ])
    assert any('differing case' in e for e in errors)


def test_case_collision_on_case_sensitive_ats_is_a_warning():
    errors, warnings = vc.validate([
        {'name': 'A', 'ats': 'ashby', 'slug': 'Commure'},
        {'name': 'B', 'ats': 'ashby', 'slug': 'commure'},
    ])
    assert errors == []
    assert any('differing case' in w for w in warnings)


def test_rejects_whitespace_in_slug():
    errors, _ = vc.validate([{'name': 'X', 'ats': 'lever', 'slug': ' x '}])
    assert any('whitespace' in e for e in errors)


def test_rejects_non_boolean_unresponsive():
    errors, _ = vc.validate([
        {'name': 'X', 'ats': 'lever', 'slug': 'x', 'unresponsive': 'yes'}
    ])
    assert any('must be a boolean' in e for e in errors)
