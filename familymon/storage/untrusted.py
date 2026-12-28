"""Reading files that somebody other than root can put there.

Root reads the dashboard's requests and the child's Steam library. A plain
`read_text()` there waits for ever on a FIFO, follows a symlink to a device
that never ends, or loads a file of any size.
"""

import os
import stat
from pathlib import Path


def read_untrusted(path: Path, max_bytes: int) -> tuple[bytes, os.stat_result]:
    """At most the first `max_bytes` of a regular file, and its stat (compare
    `st_size` to see whether that was all). Never blocks and never follows a
    symlink in the last component. Raises OSError, or ValueError when it is
    not a regular file."""
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    with os.fdopen(fd, "rb") as f:
        st = os.fstat(f.fileno())
        if not stat.S_ISREG(st.st_mode):
            raise ValueError("not a regular file")
        return f.read(max_bytes), st
