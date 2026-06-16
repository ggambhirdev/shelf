"""Scraper package.

Shared HTTP settings live here so they're defined once.
"""
import os

# Browser-like User-Agent. Required by some ATS endpoints — Workday's CxS API
# returns 403 to a bare requests UA — and sent by the others to be safe.
# Centralized so the (eventually stale) browser version is updated in one place;
# override per-environment with the USER_AGENT env var if it ever gets blocked.
USER_AGENT = os.environ.get(
    "USER_AGENT",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
)
