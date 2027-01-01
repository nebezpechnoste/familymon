"""The child's to-do list as familymon keeps it: a switch in the policy and a file.
Until all of the list is approved, the day stays in school time.

The rules are in policy/todo_rules.py. "Free time" and the YouTube button are the
parent's way past the list; they know nothing of it, so they work when the file is
damaged.
"""

import contextlib
import fcntl
import json
import os
import tempfile
from collections.abc import Callable, Iterator
from datetime import date
from pathlib import Path
from typing import Any

from familymon.policy.enforcement import PolicyError
from familymon.policy.todo_rules import TodoError, TodoList
from familymon.storage.perms import secure


def parse_todo(policy: dict[str, Any]) -> bool:
    """The `todo` section of policy.yaml: does the list hold the day?"""
    node = policy.get("todo")
    if node is None or node is False:
        return False
    if not isinstance(node, dict) or set(node) != {"enabled"} or type(node["enabled"]) is not bool:
        raise PolicyError("todo must be {enabled: true} or {enabled: false}")
    return node["enabled"]


def list_holds(policy: dict[str, Any], path: Path, day: date) -> tuple[bool, str | None]:
    """Does the list hold `day`, and what is wrong with it, if anything.

    Never raises: the lesson rules must go on whatever happened to the list.
    One that cannot be read holds, or damaging it would open the day; free time
    switched on by hand is the way out."""
    try:
        return parse_todo(policy) and TodoStore(path).load().holds(day), None
    except Exception as e:  # broad on purpose, see docstring
        return True, str(e) or type(e).__name__


@contextlib.contextmanager
def file_lock(path: Path) -> Iterator[None]:
    """One change of `path` at a time. Root only: whoever can open a lock file can
    also hold it."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(path.with_name(f".{path.name}.lock"), os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def save_json(path: Path, data: dict[str, Any]) -> None:
    """Temp file and rename: timers and the dashboard read without the lock."""
    fd, name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    tmp = Path(name)
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(data, f, indent=1, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        secure(tmp, shared=True)
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


class TodoStore:
    """`todo.json`, written by root only and readable by the dashboard's group."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def load(self) -> TodoList:
        """No file is an empty list. A damaged one is an error and not an empty
        list, which would open the day without a word."""
        try:
            return TodoList.from_dict(json.loads(self.path.read_text()))
        except FileNotFoundError:
            return TodoList()
        except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError) as e:
            raise TodoError(f"{self.path} cannot be read: {e!r}") from None

    def change(self, how: Callable[[TodoList], TodoList], today: date) -> TodoList:
        """The one way to write: load, change and save with nobody in between.
        A damaged file is left as it is."""
        with file_lock(self.path):
            before = self.load()
            after = how(before)
            if after is not before:
                after = after.pruned(today)
                save_json(self.path, after.to_dict())
            return after
