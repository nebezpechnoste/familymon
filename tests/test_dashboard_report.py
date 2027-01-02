from contextlib import nullcontext
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from familymon import __version__
from familymon.dashboard import app, report
from familymon.policy.routines import Period, RoutineStore
from familymon.relay.report import MAX_BYTES, MAX_TASKS, decode

NOW = datetime(2027, 1, 2, 16, 20, 5)
MARK = "PRIVATE-MARKER"


@pytest.fixture
def sources():
    controls = {
        "routine": {
            "active": "break",
            "end": "2027-01-02T18:00:00",
            "pending": False,
            "label": MARK,
            "then": {"label": MARK},
        },
        "block": {"up": True, "subject": MARK, "until": "18:00"},
        "limits": {
            "games_left_seconds": 7859,
            "games_limit_seconds": 9000,
            "open_until": "22:00",
            "stays_closed": None,
        },
        "extra": {"open_until": MARK},
        "games": {"off": False, "from": MARK, "failing": False},
        "youtube": {"by_hand": MARK},
        "todo": {
            "holds": False,
            "error": None,
            "tasks": [
                {
                    "id": MARK,
                    "title": "A task",
                    "counts": True,
                    "state": "claimed",
                    "study": {"link": MARK, "theme": MARK},
                    "every": [MARK],
                },
                {"id": MARK, "title": "Another task", "counts": False, "state": "approved"},
                {"id": MARK, "title": "A third task", "counts": False, "state": "open"},
            ],
            "other_tasks": [{"title": MARK}],
        },
        "control": {"why_not": MARK},
        "last_request": {"message": MARK},
        "future_state_field": MARK,
    }
    day = {
        "date": MARK,
        "blocks": [
            {
                "title": MARK,
                "url": MARK,
                "wm_class": MARK,
                "category": MARK,
                "file": MARK,
                "screenshot_path": MARK,
                "evidence": MARK,
            },
        ],
        "routines": [{"label": MARK}],
        "school_break": MARK,
        "personal_time_spans": [{"start": MARK}],
        "heartbeat": {"status": "ok", "session": MARK, "last_capture_at": MARK, "checked_at": MARK},
        "capture_problems": {MARK: 1},
        "seconds_per_category": {"school": 3480, "games": 1201, "unknown": 70, MARK: 600},
        "conflicts": [
            {
                "duration_seconds": 420,
                "conflict_subject": MARK,
                "detail": MARK,
                "category": MARK,
                "start": MARK,
                "end": MARK,
            },
        ],
        "future_day_field": MARK,
    }
    return controls, day


def test_report_allow_list(sources):
    raw = report.build(NOW, *sources, 0)
    assert MARK.encode() not in raw
    assert decode(raw.decode()) == {
        "type": "report",
        "v": 1,
        "at": NOW.astimezone().isoformat(),
        "date": "2027-01-02",
        "version": __version__,
        "now": {
            "kind": "break",
            "by": "hand",
            "until": NOW.replace(hour=18, minute=0, second=0).astimezone().isoformat(),
        },
        "minutes": {"school": 58, "games": 20, "unknown": 1},
        "games": {"left": 130, "limit": 150, "off_today": False},
        "open_until": "22:00",
        "recording": {"ok": True, "since": None},
        "tasks": [
            {"title": "A task", "state": "waiting", "counts": True},
            {"title": "Another task", "state": "done", "counts": False},
            {"title": "A third task", "state": "open", "counts": False},
        ],
        "distractions": {"count": 1, "minutes": 7},
        "questions": 0,
    }


def test_school_task_or_unknown_status(sources):
    controls, day = sources
    # A break being announced isn't in force yet. The policy still holds.
    controls["routine"]["pending"] = True
    controls["limits"] = None
    day["heartbeat"].update(status="stale", last_capture_at="2027-01-02T16:12:00")
    data = decode(report.build(NOW, *sources, 0).decode())
    assert data["now"] == {
        "kind": "school",
        "by": "schedule",
        "until": NOW.replace(hour=18, minute=0, second=0).astimezone().isoformat(),
    }
    assert data["open_until"] is None
    assert data["games"] == {"left": None, "limit": None, "off_today": False}
    assert data["recording"] == {
        "ok": False,
        "since": NOW.replace(minute=12, second=0).astimezone().isoformat(),
    }

    controls["todo"]["holds"] = True
    controls["todo"]["error"] = MARK
    day["heartbeat"]["status"] = "watcher_down"
    data = decode(report.build(NOW, *sources, 0).decode())
    assert data["now"] == {"kind": "school", "by": "tasks", "until": None}
    assert data["tasks"] is None
    assert data["recording"] == {"ok": None, "since": None}

    controls["block"]["up"] = False
    day["heartbeat"].update(status="never", last_capture_at=None)
    data = decode(report.build(NOW, *sources, 0).decode())
    assert data["now"] == {"kind": None, "by": None, "until": None}
    assert data["recording"] == {"ok": False, "since": None}


def test_report_keeps_the_routine_that_holds_during_break_notice(tmp_path, monkeypatch, sources):
    monkeypatch.setenv("FAMILYMON_STATE_DIR", str(tmp_path))
    monkeypatch.setattr(app, "CHROME_POLICY_DIR", tmp_path)
    before = Period("free", NOW - timedelta(hours=1), NOW + timedelta(minutes=5))
    pause = Period("break", NOW + timedelta(minutes=2), NOW + timedelta(minutes=30))
    RoutineStore(app.routines_path()).save([before, pause])
    assert app._controls(NOW, None)["routine"]["pending"]
    controls = app._controls(NOW, None, include_pending=False)
    data = decode(report.build(NOW, controls, sources[1], 0).decode())
    assert data["now"] == {
        "kind": "free",
        "by": "hand",
        "until": before.end.astimezone().isoformat(),
    }


@pytest.mark.parametrize("over", [(), ("break",)])
def test_the_notice_of_bedtime_keeps_what_still_holds(tmp_path, monkeypatch, sources, over):
    monkeypatch.setenv("FAMILYMON_STATE_DIR", str(tmp_path))
    monkeypatch.setattr(app, "CHROME_POLICY_DIR", tmp_path)
    before = Period("free", NOW - timedelta(hours=1), NOW + timedelta(minutes=3))
    night = Period("bedtime", before.end, NOW + timedelta(hours=6))
    pauses = [Period(r, NOW + timedelta(minutes=2), NOW + timedelta(minutes=30)) for r in over]
    RoutineStore(app.routines_path()).save([before, night, *pauses])
    controls = app._controls(NOW, None, include_pending=False)
    data = decode(report.build(NOW, controls, sources[1], 0).decode())
    until = before.end.astimezone().isoformat()
    assert data["now"] == {"kind": "free", "by": "hand", "until": until}


def test_only_the_number_of_unknown_programs_is_told(tmp_path, monkeypatch, sources):
    monkeypatch.setenv("FAMILYMON_STATE_DIR", str(tmp_path))
    monkeypatch.setattr(app, "CHROME_POLICY_DIR", tmp_path)
    monkeypatch.setattr(app, "day_summary", lambda *args: sources[1])
    asked = {"open": [{"name": MARK, "path": MARK}] * 5, "more": 2}
    monkeypatch.setattr(app, "read_questions", lambda *args: asked)
    made = []
    monkeypatch.setattr(
        app.day_report, "listen", lambda path, build: made.append(build) or nullcontext()
    )
    web = app.create_app(user="parent", pwd="only-a-test", report_socket=tmp_path / "r.sock")
    with TestClient(web):
        raw = made[0]()
    assert decode(raw.decode())["questions"] == 7
    assert MARK.encode() not in raw


def test_used_up_time_is_not_open(sources):
    sources[0]["limits"]["stays_closed"] = "time"
    assert decode(report.build(NOW, *sources, 0).decode())["open_until"] is None


@pytest.mark.parametrize("char", ["é", "🧩", "\0"])
def test_task_and_utf8_byte_limits(sources, char):
    controls, _ = sources
    controls["todo"]["tasks"] = [
        {"title": str(i).ljust(2) + char * 200, "counts": True, "state": "open"} for i in range(60)
    ]
    raw = report.build(NOW, *sources, 0)
    tasks = decode(raw.decode())["tasks"]
    assert len(raw) <= MAX_BYTES
    assert 0 < len(tasks) <= MAX_TASKS
    assert (len(tasks) == MAX_TASKS) == (char == "é")
    for i, task in enumerate(tasks):
        assert task["title"] == str(i).ljust(2) + char * 118
