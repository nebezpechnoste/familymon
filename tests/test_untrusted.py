"""Reading files that somebody other than root can put there."""

from pathlib import Path

import pytest

from familymon.storage.untrusted import read_untrusted


def _open_files():
    return len(list(Path("/proc/self/fd").iterdir()))


def test_a_directory_in_place_of_a_file_leaves_nothing_open(tmp_path):
    """The capture service reads such names for as long as it runs. Each one left
    open would bring it closer to the limit, where it can start nothing more."""
    d = tmp_path / "x.json"
    d.mkdir()
    before = _open_files()
    for _ in range(20):
        with pytest.raises(ValueError, match="regular file"):
            read_untrusted(d, 10)
    assert _open_files() == before


def test_a_regular_file_is_read_up_to_the_limit(tmp_path):
    path = tmp_path / "x"
    path.write_bytes(b"0123456789")
    before = _open_files()
    data, st = read_untrusted(path, 4)
    assert (data, st.st_size) == (b"0123", 10)
    assert _open_files() == before
