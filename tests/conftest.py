"""For every test: this computer's own timekpr is out of reach."""

import pytest

from familymon import ops


@pytest.fixture(autouse=True)
def _no_real_timekpr(monkeypatch):
    """Whether a routine touches the allowed hours depends on the time of day,
    so a test that forgot its fake would find the real one only at night."""

    def refuse():
        raise AssertionError("this test needs a fake timekpr (transport=...)")

    monkeypatch.setattr(ops, "_transport", refuse)
