"""Tests for dedup.py — posting hashing and cross-run deduplication."""
import dedup


def _posting(company, title, location):
    return {'company': company, 'title': title, 'location': location}


def test_hash_is_stable():
    a = dedup.posting_hash("Cloudflare", "SWE Intern", "Austin, TX")
    b = dedup.posting_hash("Cloudflare", "SWE Intern", "Austin, TX")
    assert a == b


def test_hash_is_case_and_whitespace_insensitive():
    a = dedup.posting_hash("Cloudflare", "SWE Intern", "Austin, TX")
    b = dedup.posting_hash("CLOUDFLARE", "swe intern", "Austin, TX")
    assert a == b


def test_hash_distinguishes_fields():
    base = dedup.posting_hash("Cloudflare", "SWE Intern", "Austin, TX")
    assert base != dedup.posting_hash("Fastly", "SWE Intern", "Austin, TX")
    assert base != dedup.posting_hash("Cloudflare", "SRE Intern", "Austin, TX")
    assert base != dedup.posting_hash("Cloudflare", "SWE Intern", "Remote")


def test_unseen_postings_are_new_and_get_ids():
    postings = [_posting("Cloudflare", "SWE Intern", "Austin, TX")]
    new, seen = dedup.dedup_postings(postings, set())
    assert len(new) == 1
    assert new[0]['id'] == dedup.posting_hash("Cloudflare", "SWE Intern", "Austin, TX")
    assert new[0]['id'] in seen


def test_previously_seen_postings_are_not_new():
    posting = _posting("Cloudflare", "SWE Intern", "Austin, TX")
    _, seen = dedup.dedup_postings([posting], set())
    new, _ = dedup.dedup_postings([posting], seen)
    assert new == []


def test_duplicates_within_one_run_collapse():
    posting = _posting("Cloudflare", "SWE Intern", "Austin, TX")
    new, _ = dedup.dedup_postings([posting, dict(posting), dict(posting)], set())
    assert len(new) == 1


def test_seen_set_accumulates_across_runs():
    first = _posting("Cloudflare", "SWE Intern", "Austin, TX")
    second = _posting("Fastly", "SWE Intern", "Remote")
    _, seen = dedup.dedup_postings([first], set())
    new, seen = dedup.dedup_postings([second], seen)
    assert len(new) == 1
    assert len(seen) == 2


def test_dedup_does_not_mutate_input():
    posting = _posting("Cloudflare", "SWE Intern", "Austin, TX")
    dedup.dedup_postings([posting], set())
    assert 'id' not in posting
