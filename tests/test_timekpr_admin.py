import pytest

from familymon.policy import timekpr_admin
from familymon.policy.enforcement import Change, HourWindow
from familymon.policy.timekpr_admin import (
    LiveTimekpr,
    TimekprError,
    _normalize_activities,
    _normalize_day_aligned,
    _normalize_hours,
)


def test_normalize_day_aligned_full_week():
    days, limits = _normalize_day_aligned(
        ["1", "2", "3", "4", "5", "6", "7"],
        [7200, 7200, 7200, 7200, 7200, 14400, 14400],
        "t",
    )
    assert days == (1, 2, 3, 4, 5, 6, 7)
    assert limits == (7200,) * 5 + (14400, 14400)


def test_normalize_day_aligned_partial_week_spreads_zeroes():
    # timekpr's limits array aligns to the allowed-days list; disallowed days
    # must come back as 0 on the fixed Mon..Sun axis.
    days, limits = _normalize_day_aligned(["1", "3", "7"], [100, 300, 700], "t")
    assert days == (1, 3, 7)
    assert limits == (100, 0, 300, 0, 0, 0, 700)


def test_normalize_day_aligned_rejects_misaligned():
    with pytest.raises(TimekprError):
        _normalize_day_aligned(["1", "2"], [100], "t")


def test_normalize_hours_from_dbus_shape():
    # Real shape from getUserInformation(user, "F"): per-day dicts keyed by
    # hour string, valued {SMIN, EMIN, UACC}.
    config = {
        "ALLOWED_HOURS_1": {
            "7": {"STARTMIN": 0, "ENDMIN": 60, "UACC": False},
            "8": {"STARTMIN": 0, "ENDMIN": 60, "UACC": False},
            "21": {"STARTMIN": 0, "ENDMIN": 45, "UACC": False},
        },
        "ALLOWED_HOURS_2": {},
        # days 3-7 absent entirely
    }
    hours = _normalize_hours(config)
    assert hours[0] == (HourWindow(7), HourWindow(8), HourWindow(21, 0, 44))
    assert hours[1] == ()
    assert hours[6] == ()


def test_normalize_hours_real_dbus_shape_with_partial_hour():
    # Exactly what getUserInformation returned after 22[00-14] was set. The end is
    # exclusive: 22:13 is the last allowed minute.
    config = {
        "ALLOWED_HOURS_5": {
            "7": {"STARTMIN": 0, "ENDMIN": 60, "UACC": 0},
            "22": {"STARTMIN": 0, "ENDMIN": 14, "UACC": 0},
        }
    }
    hours = _normalize_hours(config)
    assert hours[4] == (HourWindow(7), HourWindow(22, 0, 13))
    assert [w.cli() for w in hours[4]] == ["7", "22[00-14]"]


def test_normalize_activities_pairs():
    acts = _normalize_activities(
        [["steam", "Steam"], [".*common/Factorio.*", "Factorio"], ["", "junk"]]
    )
    assert [(a.mask, a.description) for a in acts] == [
        ("steam", "Steam"),
        (".*common/Factorio.*", "Factorio"),
    ]


def _change(setting: str, *args: str) -> Change:
    return Change(setting, "", "", args)


def test_a_refused_game_list_does_not_hold_up_limits_and_hours(tmp_path, monkeypatch):
    """The real thing: Linux starts no program with an argument above 128 KiB."""
    done = tmp_path / "done"
    fake = tmp_path / "timekpra"
    fake.write_text(f'#!/bin/sh\necho "$1" >> {done}\n')
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:/usr/bin:/bin")
    changes = [
        _change("daily_limits", "--settimelimits", "kid", "1"),
        _change("playtime_activities", "--setplaytimeactivities", "kid", "x" * 200_000),
        _change("playtime_daily_limits", "--setplaytimelimits", "kid", "1"),
        _change("allowed_hours[monday]", "--setallowedhours", "kid", "1", "7"),
    ]
    with pytest.raises(TimekprError, match=r"did not start.*every other change was made"):
        LiveTimekpr().apply(changes)
    assert done.read_text().split() == [
        "--settimelimits",
        "--setplaytimelimits",
        "--setallowedhours",
    ]


def test_any_other_failure_still_stops_the_apply(monkeypatch):
    seen = []

    def refuse(what, args):
        seen.append(args[0])
        raise TimekprError("no")

    monkeypatch.setattr(timekpr_admin, "_timekpra", refuse)
    with pytest.raises(TimekprError, match=r"^no$"):
        LiveTimekpr().apply(
            [_change("daily_limits", "--settimelimits"), _change("x", "--setallowedhours")]
        )
    assert seen == ["--settimelimits"]


def test_a_second_timekpra_does_nothing_and_exits_0(monkeypatch):
    from types import SimpleNamespace

    from familymon.policy import timekpr_admin

    busy = 'Timekpr-nExT "timekpra" is already running for user "root"\n'
    answers = [busy, busy, ""]
    monkeypatch.setattr(timekpr_admin.time, "sleep", lambda _: None)
    monkeypatch.setattr(
        timekpr_admin.subprocess,
        "run",
        lambda *_, **__: SimpleNamespace(returncode=0, stdout=answers.pop(0), stderr=""),
    )
    timekpr_admin._timekpra("give", ["--setplaytimeleft", "kid", "+", "60"])
    assert answers == []
    answers[:] = [busy] * 20
    with pytest.raises(timekpr_admin.TimekprError, match="another timekpra is running"):
        timekpr_admin._timekpra("give", [])
    answers[:] = ["FAILED to obtain connection to timekpr. Please check"]
    with pytest.raises(timekpr_admin.TimekprError, match="failed"):
        timekpr_admin._timekpra("give", [])
