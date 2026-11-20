"""Shared Hypothesis settings. B02 criterion 2: every property runs at least 500 examples."""

from __future__ import annotations

from hypothesis import settings

MIN_EXAMPLES = 500

# deadline=None: these are pure functions, but CI machines can be slow; a timing flake isn't a finding.
PROPERTY = settings(max_examples=MIN_EXAMPLES, deadline=None)
