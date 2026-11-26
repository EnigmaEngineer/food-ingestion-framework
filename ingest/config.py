"""Every credential this project reads comes from here and nowhere else.

There is exactly one, and nothing in the repository needs it today. The public half of
the USDA Market News service answers without authentication and that is the half the
framework polls. The report row endpoint is a different matter and ingest/usda.py
records what it answers to an unauthenticated caller.

Keeping the read in one function is not tidiness. A fixture key copied into five test
files is five places a scanner can find something that looks live, and the fix for that
is structural rather than three hand edits.
"""

import os

MARKET_API_KEY_VAR = "FOODINGEST_MARKET_API_KEY"


def market_api_key():
    """Return the market news API key, or None when the environment does not set it."""
    value = os.environ.get(MARKET_API_KEY_VAR)
    return value or None


def have_market_api_key():
    return market_api_key() is not None
