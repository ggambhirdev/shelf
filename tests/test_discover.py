"""Tests for discover.py — deriving ATS + identifier from an apply URL.

Discovery appends straight to companies.yaml with no human review, so it must
only fire on structurally unambiguous URLs. These tests pin that down.
"""
import pytest

import discover


@pytest.mark.parametrize("url,ats,info", [
    ("https://jobs.ashbyhq.com/scale/1234-abcd",
     "ashby", {'slug': 'scale'}),
    ("https://boards.greenhouse.io/cloudflare/jobs/5678",
     "greenhouse", {'slug': 'cloudflare'}),
    ("https://job-boards.greenhouse.io/doordashusa/jobs/1",
     "greenhouse", {'slug': 'doordashusa'}),
    ("https://jobs.lever.co/anthropic/abc-123",
     "lever", {'slug': 'anthropic'}),
    ("https://jobs.gem.com/someco/post-1",
     "gem", {'slug': 'someco'}),
    ("https://nvidia.wd5.myworkdayjobs.com/NVIDIAExternalCareerSite/job/x",
     "workday", {'tenant': 'nvidia', 'dc': 'wd5', 'site': 'NVIDIAExternalCareerSite'}),
])
def test_recognized_ats_urls_parse(url, ats, info):
    assert discover.parse_ats_from_url(url) == (ats, info)


@pytest.mark.parametrize("url", [
    "https://careers.google.com/jobs/results/123",
    "https://www.metacareers.com/jobs/123",
    "https://example.com/careers",
    "https://icims.com/jobs/1234/intern/job",
    "",
    # Right host, but http:// — patterns are anchored on https:// so this is
    # not a match. Better to skip than to guess.
    "http://jobs.lever.co/anthropic/abc-123",
])
def test_unrecognized_urls_return_none(url):
    assert discover.parse_ats_from_url(url) is None


def test_query_and_fragment_do_not_leak_into_slug():
    ats, info = discover.parse_ats_from_url(
        "https://jobs.ashbyhq.com/scale?utm_source=x#top"
    )
    assert (ats, info) == ("ashby", {'slug': 'scale'})


def test_sources_are_aggregator_tiers_only():
    # Tier 1 is already curated; discovery must only mine Tier 2/3 postings.
    assert discover.SOURCES == {'simplifyjobs', 'a16z', 'sequoia', 'yc'}
