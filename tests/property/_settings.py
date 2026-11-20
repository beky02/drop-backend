"""Shared Hypothesis settings. B02 criterion 2: every property runs at least 500 examples.

`make verify` (and CI) runs the full 500. `make check` sets DROP_FAST_PROPERTIES=1 to run 100 so the fast
gate stays near its ~5 s budget; it is a smoke run, not the acceptance evidence.
"""

from __future__ import annotations

import os

from hypothesis import settings

MIN_EXAMPLES = 500
FAST_EXAMPLES = 100
FAST = os.environ.get("DROP_FAST_PROPERTIES") == "1"

# deadline=None: these are pure functions, but CI machines can be slow; a timing flake isn't a finding.
PROPERTY = settings(max_examples=FAST_EXAMPLES if FAST else MIN_EXAMPLES, deadline=None)
