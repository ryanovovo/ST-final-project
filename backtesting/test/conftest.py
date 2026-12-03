"""Hypothesis profiles for the differential tests (#48).

Select one with pytest's ``--hypothesis-profile`` option:

- ``ci``: a fixed number of examples, generated the same way on every run
  (``derandomize=True``), so a CI result can be reproduced locally from the same
  commit. The CI job uses it on pull requests.
- ``thorough``: ten times as many random examples, for manual and scheduled runs.

Without the option, Hypothesis uses its ``default`` profile (100 random examples),
or ``ci`` when the ``CI`` environment variable is set, as on GitHub Actions.

A profile only sets what a test leaves out: a test that passes ``max_examples`` to
``@settings`` keeps that number under every profile.
"""
from hypothesis import HealthCheck, settings

# Hypothesis's built-in ci profile already sets derandomize=True, database=None,
# deadline=None, print_blob=True (prints @reproduce_failure on a failure) and
# suppresses the too_slow health check.
settings.register_profile('ci', settings.get_profile('ci'), max_examples=200)
settings.register_profile(
    'thorough', settings.get_profile('default'), max_examples=2000,
    deadline=None, print_blob=True, suppress_health_check=[HealthCheck.too_slow])
