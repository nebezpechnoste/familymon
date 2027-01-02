#!/usr/bin/env python3
"""Two made-up laptops for trying the app without a real one.

    python3 dev/fake_dashboard.py            # ports 8441 and 8442, user parent, password secret

Speaks docs/reference/dashboard-api.md with invented data. From the Android
emulator the addresses are 10.0.2.2:8441 and 10.0.2.2:8442. Keys and
certificates live in a temporary folder and are gone afterwards; with
`--keys DIR` they stay the same from run to run.

A press changes the state for a while, as on a real laptop. `POST /fake` with
JSON sets anything by hand, without a login, for example:
    curl -k https://127.0.0.1:8441/fake -d '{"heartbeat": {"status": "dead"}}'
Special keys: "fake_outcome" (refused, timeout, pending) answers the next press
that way; the result of a pending one comes 15 seconds later. "fake_hang"
(seconds) delays the answer, "fake_drop" closes the connection instead.
"fake_study" is how the study app behaves from now on: "ok" (answers after 3
seconds), "slow" (after 20), "silent" (never), "fault", "old" (its numbers are
too old to add from), "empty", "warn" (every warning in the preview) or "none"
(an older familymon, which cannot add study tasks).
"""

import argparse
import base64
import hashlib
import json
import socket
import ssl
import subprocess
import tempfile
import threading
import time
import uuid
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

LOGIN = "Basic " + base64.b64encode(b"parent:secret").decode()
LABELS = {"school": "School time", "free": "Free time", "bedtime": "Bedtime", "break": "Break"}


def stamp(t: datetime) -> str:
    return t.isoformat(timespec="seconds")


def midnight() -> datetime:
    return datetime.combine(datetime.now().date() + timedelta(days=1), datetime.min.time())


def questions(themes: list[dict]) -> dict:
    return {key: sum(t[key] for t in themes) for key in ("closed", "total", "right")}


class Laptop:
    def __init__(self, busy: bool) -> None:
        self.lock = threading.Lock()
        self.failures = 0
        self.special: dict = {}
        self.study = "ok"
        self.asked: datetime | None = None
        self.numbers_at: str | None = None
        self.themes = [
            {"id": name, "week": week, "title": title, "closed": closed, "total": 14, "right": right}
            for name, week, title, closed, right in [
                ("primes", 1, "Prime factors", 14, 12),
                ("powers", 1, "Powers and roots", 14, 7),
                ("fractions", 2, "Fractions", 14, 13),
                ("decimals", 2, "Recurring <b>decimals</b> " + "and more " * 12, 3, 2),
                ("algebra", 3, "Algebraic manipulation", 10, 8),
                ("ratio", 3, "Ratio and proportion", 0, 0),
                *((f"theme-{n}", 4 + n // 2, f"Theme {n + 1}", 0, 0) for n in range(16)),
            ]
        ]
        self.state = {
            "api": 1,
            "routine": None,
            "block": {"up": busy, "subject": "Maths" if busy else None, "until": None},
            "limits": {
                "games_left_seconds": 1500 if busy else 5400,
                "games_limit_seconds": 5400,
                "time_left_seconds": None if busy else 9000,
                "open_now": True,
                "open_until": "21:00",
            },
            "extra": {"games_minutes_given": 0, "games_minutes_max": 120, "open_until": None},
            "games": {"off": False, "from": None},
            "youtube": {"by_hand": None, "blocked": False, "failing": False},
            "todo": {
                "holds": False,
                "error": None,
                "tasks": [
                    {"id": "3f9c2a1b5d7e8064", "title": "Empty the dishwasher", "state": "claimed",
                     "counts": True, "every": ["monday", "tuesday"]},
                    {"id": "5b1e7c9d2f4a6038", "title": "Tidy up", "state": "open", "counts": True, "every": None},
                    {"id": "7d3a9e1c4b6f8052", "title": "Buy " + "very " * 30 + "ripe bananas", "state": "open",
                     "counts": False, "every": None},
                ],
            },
            "control": {"enabled": True, "why_not": None, "break_minutes": 30},
            "last_request": None,
            "heartbeat": {"status": "ok" if busy else "idle", "session": "active", "age_seconds": 12.0},
            "capture_problems": {
                "capture_failed": 0,
                "capture_tamper": 0,
                "fake_lock": 0,
                "hidden_window": 0,
            },
            "seconds_per_category": (
                {"homework": 5400.0, "games": 3900.0, "video": 1260.0, "messaging": 900.0,
                 "browsing_other": 600.0, "music": 300.0, "idle": 120.0}
                if busy else {"school": 7200.0, "music": 1800.0}
            ),
            "conflicts": (
                [{"start": f"{datetime.now():%Y-%m-%d}T10:05:00",
                  "end": f"{datetime.now():%Y-%m-%d}T10:12:00",
                  "duration_seconds": 420.0, "category": "video", "subject": "Maths"}]
                if busy else []
            ),
            "programs": {
                "open": (
                    [{"name": "sonic <b>fine</b>", "file": "/home/kid/sonic", "seconds_today": 720,
                      "asked_at": f"{datetime.now():%Y-%m-%d}T09:02:00"}]
                    if busy else []
                ),
                "more": 0,
            },
            "school_break": None,
            "a_field_from_the_future": [1, 2, 3],
        }

    def now(self) -> dict:
        now = datetime.now()
        with self.lock:
            r = self.state["routine"]
            if r and r["end"] <= stamp(now):
                self.state["routine"] = r = r["then"]
            if r:
                r["pending"] = r["start"] > stamp(now)
            if self.state["limits"] is not None:
                self.state["limits"]["at"] = stamp(now)
            block, todo = self.state["block"], self.state["todo"]
            if todo:
                todo["study_tasks"] = self.study != "none"
                waits = any(t["counts"] for t in todo["tasks"])
                todo["holds"] = waits and not block["up"] and not (r and r["active"] == "free")
                if todo["holds"]:
                    block = {"up": True, "subject": "To-do list", "until": None}
            return {
                **self.state,
                "block": block,
                "now": now.astimezone().isoformat(timespec="seconds"),
                "date": f"{now:%Y-%m-%d}",
            }

    def _on_list(self) -> list[dict]:
        todo = self.state["todo"] or {"tasks": []}
        return [t for t in todo["tasks"] if t.get("study") and t["state"] != "approved"]

    def study_list(self) -> dict:
        now = datetime.now().astimezone()
        with self.lock:
            waited = (now - self.asked).total_seconds() if self.asked else None
            wait = {"slow": 20, "silent": 60}.get(self.study, 3)
            if waited is not None and waited >= wait:
                self.asked = None
                if self.study not in ("silent", "fault"):
                    self.numbers_at = now.isoformat(timespec="seconds")
            at = self.numbers_at
            fault = None
            if self.asked:
                state = "asking"
            elif self.study in ("silent", "fault"):
                state = "fault"
                fault = "the study app shows another certificate" if self.study == "fault" else None
            elif at is None:
                state = "never"
            else:
                is_old = now - datetime.fromisoformat(at) > timedelta(minutes=10)
                state = "old" if is_old or self.study == "old" else "ready"
            tasks = self._on_list()
            return {
                "state": state,
                "at": at,
                "fault": fault,
                "missing": 2 if self.study == "warn" else 0,
                "weeks": self._weeks(tasks) if at and self.study != "empty" else [],
                "on_list": [
                    {"id": t["id"], "title": t["title"], **{k: t["study"][k] for k in ("closed", "total", "right")}}
                    for t in tasks
                ],
            }

    def _weeks(self, tasks: list[dict]) -> list[dict]:
        taken = {name for t in tasks for name in t["study"]["themes"]}

        def row(themes: list[dict], pick: str) -> dict:
            sums = questions(themes)
            why = None
            if sums["closed"] == sums["total"]:
                why = f"finished, {sums['right']} of {sums['total']} right"
            elif all(t["id"] in taken for t in themes):
                why = "already on the list"
            elif any(t["id"] in taken for t in themes):
                why = "One theme is on the list already. Tick the others, or remove it first."
            return {**sums, "pick": None if why else pick, "why_not": why}

        weeks = []
        for week in sorted({t["week"] for t in self.themes}):
            of_week = [t for t in self.themes if t["week"] == week]
            weeks.append({
                "week": week, "subject": "maths", "title": f"Week {week}",
                **row(of_week, f"week:{of_week[0]['id']}"),
                "themes": [{"id": t["id"], "title": t["title"], **row([t], f"theme:{t['id']}")} for t in of_week],
            })  # fmt: skip
        return weeks

    def press_study(self, form: dict[str, str]) -> dict:
        now = datetime.now()
        what = form["study"]
        rid = uuid.uuid4().hex
        outcome = self.special.pop("fake_outcome", "ok")
        error = preview = None
        if outcome == "refused":
            error = "something changed since you looked, please look again"
        with self.lock:
            if outcome == "ok" and what != "look" and form["day"] != f"{now:%Y-%m-%d}":
                outcome, error = "refused", "that list was of another day"
            elif outcome == "ok" and what == "look":
                self.asked = now.astimezone()
            elif outcome == "ok" and what == "remove":
                left = [t for t in self.state["todo"]["tasks"] if t["id"] != form["task"]]
                if len(left) == len(self.state["todo"]["tasks"]):
                    outcome, error = "refused", "that task is not on the list any more"
                self.state["todo"]["tasks"] = left
            elif outcome == "ok" and form["list"] != self.numbers_at:
                outcome, error = "refused", "something changed since you looked, please look again"
            elif outcome == "ok":
                preview = self._preview(form, now)
                if what == "add" and form["counts_from"] != preview["counts_from"]:
                    outcome, error = "refused", "something changed since you looked, please look again"
                elif what == "add":
                    self._add(form, preview, now)
                if what == "add":
                    preview = None
            last = {"id": rid, "action": f"study-{what}", "ok": outcome != "refused", "error": error, "at": stamp(now)}
            if what in ("look", "try"):
                pass  # they change nothing and do not show in the state
            elif outcome == "pending":
                threading.Timer(15, self.state.update, [{"last_request": last}]).start()
            elif outcome != "timeout":
                self.state["last_request"] = last
        return {"id": rid, "outcome": outcome, "error": error, "preview": preview}

    def _picked(self, form: dict[str, str]) -> list[tuple[str, list[dict]]]:
        got = []
        for pick in form["picks"].split(","):
            kind, _, name = pick.partition(":")
            theme = next(t for t in self.themes if t["id"] == name)
            if kind == "week":
                of_week = [t for t in self.themes if t["week"] == theme["week"]]
                got.append((f"Finish Week {theme['week']}", of_week))
            else:
                got.append((f"Finish {theme['title']}"[:120], [theme]))
        return got

    def _preview(self, form: dict[str, str], now: datetime) -> dict:
        warn = self.study == "warn"
        tasks = []
        for title, themes in self._picked(form):
            sums = questions(themes)
            left = sums["total"] - sums["closed"]
            tasks.append({"title": title, "themes": len(themes), "total": sums["total"], "left": left,
                          "right": sums["right"]})  # fmt: skip
        return {
            "tasks": tasks,
            "counts_from": f"{now + timedelta(days=1 if warn else 0):%Y-%m-%d}",
            "opens": form["opens"] == "1",
            "min_right": 60,
            "missing": 2 if warn else 0,
            "blocked": warn,
            "enforced": not warn,
        }

    def _add(self, form: dict[str, str], preview: dict, now: datetime) -> None:
        for title, themes in self._picked(form):
            study = {**questions(themes), "finished": False, "themes": [t["id"] for t in themes]}
            self.state["todo"]["tasks"].append(
                {"id": uuid.uuid4().hex[:16], "title": title, "state": "open", "every": None,
                 "counts": preview["counts_from"] == f"{now:%Y-%m-%d}", "study": study}
            )  # fmt: skip

    def press(self, path: str, form: dict[str, str]) -> dict:
        if path == "/study":
            return self.press_study(form)
        now = datetime.now()
        rid = uuid.uuid4().hex
        action = f"todo-{form['todo']}" if path == "/todo" else f"youtube-{form['youtube']}" if path == "/youtube" else "extra" if path == "/extra" else f"games-{form['games']}" if path == "/games" else "stop" if form["routine"] in ("schedule", "end-break") else "start"
        outcome = self.special.pop("fake_outcome", "ok")
        error = None
        if outcome == "refused":
            error = "by the rules the laptop is closed at 21:00"
        until = form.get("until")
        with self.lock:
            if outcome == "ok" and path == "/routine" and until and until <= f"{now:%H:%M}":
                outcome, error = "refused", "the end must be later today"
            elif outcome == "ok" and path == "/routine":
                self._routine(form["routine"], until, now)
            elif outcome == "ok" and path == "/games":
                off = form["games"] == "off"
                self.state["games"] = {"off": off, "from": stamp(now + timedelta(minutes=2)) if off else None}
            elif outcome == "ok" and path == "/todo" and form["day"] != f"{now:%Y-%m-%d}":
                outcome, error = "refused", "that list was of another day"
            elif outcome == "ok" and path == "/todo":
                approve = form["todo"] == "approve"
                for task in self.state["todo"]["tasks"]:
                    if task["id"] == form["task"]:
                        task.update(state="approved" if approve else "open", counts=not approve)
            elif outcome == "ok" and path == "/youtube":
                to = form["youtube"]
                self.state["youtube"] = {"by_hand": None if to == "usual" else to, "blocked": to == "block", "failing": False}
            elif outcome == "ok" and "games" in form:
                minutes = int(form["games"])
                self.state["extra"]["games_minutes_given"] += minutes
                if self.state["limits"]:
                    self.state["limits"]["games_left_seconds"] += minutes * 60
            elif outcome == "ok" and until != "00:00" and not "21:00" <= until < "24:00":
                outcome, error = "refused", "by the rules the laptop is open until 21:00"
            elif outcome == "ok":
                text = "24:00" if until == "00:00" else until
                self.state["extra"]["open_until"] = text
                if self.state["limits"]:
                    self.state["limits"]["open_until"] = text
            last = {"id": rid, "action": action, "ok": outcome != "refused", "error": error, "at": stamp(now)}
            if outcome == "pending":
                threading.Timer(15, self.state.update, [{"last_request": last}]).start()
            elif outcome != "timeout":
                self.state["last_request"] = last
        return {"id": rid, "outcome": outcome, "error": error}

    def _routine(self, name: str, until: str | None, now: datetime) -> None:
        current = self.state["routine"]
        if name == "end-break":
            self.state["routine"] = current["then"] if current else None
        elif name == "schedule":
            self.state["routine"] = None
        else:
            start = now + timedelta(minutes=2 if name in ("bedtime", "break") else 0)
            end = start + timedelta(minutes=30) if name == "break" else midnight()
            if until:
                end = datetime.combine(now.date(), datetime.strptime(until, "%H:%M").time())
            self.state["routine"] = {
                "active": name,
                "label": LABELS[name],
                "start": stamp(start),
                "end": stamp(end),
                "rest_of_day": end == midnight(),
                "pending": False,
                "then": current if name == "break" and current and current["active"] != "break" else None,
            }
        r = self.state["routine"]
        self.state["block"] = {
            "up": bool(r and r["active"] == "school"),
            "subject": "School time" if r and r["active"] == "school" else None,
            "until": "23:59" if r and r["active"] == "school" and r["rest_of_day"] else None,
        }

    def day(self, day: str) -> dict:
        def block(start: str, minutes: int, category: str, app: str | None, title: str | None, **more) -> dict:
            at = datetime.fromisoformat(f"{day}T{start}:00")
            return {
                "start": stamp(at),
                "end": stamp(at + timedelta(minutes=minutes)),
                "duration_seconds": minutes * 60.0,
                "category": category,
                "also": [],
                "wm_class": app,
                "title": title,
                "skipped_reason": None,
                "personal_time": False,
                **more,
            }

        if day < f"{datetime.now() - timedelta(days=3):%Y-%m-%d}":
            blocks = []
        else:
            blocks = [
                block("09:00", 65, "school", "google-chrome", "Lesson 4 - fractions", also=["music"]),
                block("10:05", 7, "video", "google-chrome", "Funny cats https://example.org/x - YouTube",
                      conflict_subject="Maths"),
                block("10:12", 48, "homework", "libreoffice", "Essay " + "very " * 80 + "long.odt"),
                block("13:00", 65, "games", "minecraft", "Minecraft"),
                block("20:00", 40, "messaging", None, None, personal_time=True),
            ]
        totals: dict[str, float] = {}
        for b in blocks:
            totals[b["category"]] = totals.get(b["category"], 0) + b["duration_seconds"]
        return {
            "date": day,
            "blocks": blocks,
            "seconds_per_category": totals,
            "total_captures": len(blocks) * 40,
            "conflicts": [b for b in blocks if b.get("conflict_subject")],
            "personal_time_spans": [],
            "school_break": None,
            "routines": [{"routine": "free", "label": "Free time", "start": f"{day}T13:00:00", "end": f"{day}T14:00:00"}]
            if blocks else [],
        }


class Handler(BaseHTTPRequestHandler):
    laptop: Laptop
    protocol_version = "HTTP/1.1"

    def _send(self, code: int, data: dict) -> None:
        body = json.dumps(data).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _known(self) -> bool:
        if self.laptop.failures >= 10:
            self._send(429, {"detail": "Too many wrong passwords from this address; try again in 15 minutes."})
        elif self.headers.get("Authorization") != LOGIN:
            self.laptop.failures += 1
            self._send(401, {"detail": "Unauthorized"})
        else:
            return True
        return False

    def do_GET(self) -> None:
        if not self._known():
            return
        url = urlsplit(self.path)
        if url.path == "/api/state":
            self._send(200, self.laptop.now())
        elif url.path == "/api/day":
            day = parse_qs(url.query).get("day", [f"{datetime.now():%Y-%m-%d}"])[0]
            self._send(200, self.laptop.day(day))
        elif url.path == "/api/study" and self.laptop.study != "none":
            self._send(200, self.laptop.study_list())
        else:
            self._send(404, {"detail": "Not Found"})

    def do_POST(self) -> None:
        body = self.rfile.read(int(self.headers.get("Content-Length", 0))).decode()
        if self.path == "/fake":
            with self.laptop.lock:
                for key, value in json.loads(body).items():
                    if key == "fake_study":
                        self.laptop.study = value
                        continue
                    where = self.laptop.special if key.startswith("fake_") else self.laptop.state
                    where[key] = value
            self.laptop.failures = 0
            return self._send(200, {})
        if not self._known():
            return None
        if self.path == "/study" and self.laptop.study == "none":
            return self._send(404, {"detail": "Not Found"})
        if self.headers.get("Origin") != "https://" + self.headers.get("Host", ""):
            return self._send(403, {"detail": "not sent from the dashboard page"})
        time.sleep(self.laptop.special.pop("fake_hang", 0.7))
        if self.laptop.special.pop("fake_drop", False):
            self.close_connection = True
            self.connection.close()
            return None
        form = {k: v[0] for k, v in parse_qs(body).items()}
        return self._send(200, self.laptop.press(self.path, form))


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address) -> None:
        pass  # an app that refuses the certificate hangs up; that is no news


def phone_code(cert: Path) -> str:
    pem = subprocess.run(["openssl", "x509", "-in", cert, "-noout", "-pubkey"], capture_output=True, check=True)
    der = subprocess.run(
        ["openssl", "pkey", "-pubin", "-outform", "DER"], input=pem.stdout, capture_output=True, check=True
    )
    code = hashlib.sha256(der.stdout).hexdigest()[:20].upper()
    return " ".join(code[i : i + 4] for i in range(0, 20, 4))


def serve(keys: Path, port: int, busy: bool) -> None:
    cert, key = keys / f"{port}.crt", keys / f"{port}.key"
    if not cert.exists():
        subprocess.run(
            ["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1",
             "-nodes", "-days", "30", "-subj", "/CN=familymon dashboard", "-addext",
             "subjectAltName=DNS:kid-laptop,IP:192.0.2.10", "-keyout", key, "-out", cert],
            check=True, capture_output=True,
        )  # fmt: skip
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert, key)
    handler = type("Handler", (Handler,), {"laptop": Laptop(busy), "log_message": lambda *a: None})
    # Loopback only: the emulator reaches it as 10.0.2.2, the network does not reach it at all.
    server = Server(("127.0.0.1", port), handler)
    server.socket = context.wrap_socket(server.socket, server_side=True, do_handshake_on_connect=False)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    print(f"10.0.2.2:{port}  phone code {phone_code(cert)}", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--ports", type=int, nargs="+", default=[8441, 8442])
    parser.add_argument("--keys", type=Path, help="keep keys and certificates in this folder")
    args = parser.parse_args()
    socket.setdefaulttimeout(30)
    with tempfile.TemporaryDirectory(prefix="fake-familymon-") as tmp:
        keys = args.keys or Path(tmp)
        for n, port in enumerate(args.ports):
            serve(keys, port, busy=n % 2 == 0)
        threading.Event().wait()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
