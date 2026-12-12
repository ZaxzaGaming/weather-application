"""Use the launcher's lock for offline maintenance and deployment operations."""

import os
from contextlib import contextmanager
from pathlib import Path

if os.name == "nt":
    import msvcrt
else:
    import fcntl


def acquire_data_lock(directory):
    handle = (Path(directory) / ".launcher.lock").open("a+")
    handle.seek(0, os.SEEK_END)
    if not handle.tell():
        handle.write("0")
        handle.flush()
    handle.seek(0)
    try:
        if os.name == "nt":
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as error:
        handle.close()
        raise RuntimeError("Application is running or data is locked; stop it before maintenance") from error
    return handle


@contextmanager
def locked_data(directory):
    handle = acquire_data_lock(directory)
    try:
        yield
    finally:
        handle.seek(0)
        if os.name == "nt":
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        handle.close()
