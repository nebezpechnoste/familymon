"""Reading files that somebody other than root can put there.

Root reads the dashboard's requests and the child's Steam library. A plain
`read_text()` there waits for ever on a FIFO, follows a symlink to a device
that never ends, or loads a file of any size.
"""

import os
import secrets
import shutil
import stat
from pathlib import Path


def read_untrusted(path: Path, max_bytes: int) -> tuple[bytes, os.stat_result]:
    """At most the first `max_bytes` of a regular file, and its stat (compare
    `st_size` to see whether that was all). Never blocks and never follows a
    symlink in the last component. Raises OSError, or ValueError when it is
    not a regular file."""
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise ValueError("not a regular file")
        # closefd: on a directory fdopen fails and would leave the descriptor open.
        with os.fdopen(fd, "rb", closefd=False) as f:
            return f.read(max_bytes), st
    finally:
        os.close(fd)


def discard(path: Path) -> bool:
    """Take a file out of the glob's sight, then delete it. The rename
    comes first because it always works: a directory nested deeply enough
    defeats rmtree, and would start the path unit again for ever."""
    trash = path.with_name(f".trash-{secrets.token_hex(8)}")
    try:
        path.rename(trash)
    except FileNotFoundError:
        return False
    if trash.is_dir() and not trash.is_symlink():
        shutil.rmtree(trash, ignore_errors=True)
    else:
        trash.unlink(missing_ok=True)
    return True
