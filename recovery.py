"""Small local recovery helpers. One worker per project/database is required."""
from contextlib import contextmanager
from pathlib import Path
import json
import os
import tempfile
import time
import psycopg

STATE_DIR = Path(__file__).resolve().parent / '.dailyscope_state'

@contextmanager
def execution_lock():
    """OS releases the lock on process death; never delete the lock file."""
    STATE_DIR.mkdir(exist_ok=True)
    with (STATE_DIR / 'execution.lock').open('a+b') as f:
        f.seek(0, os.SEEK_END)
        if f.tell() == 0:
            f.write(b'0'); f.flush()
        f.seek(0)
        try:
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise RuntimeError('Another DailyScope command holds the local execution lock.') from exc
        try:
            yield
        finally:
            f.seek(0)
            if os.name == 'nt':
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(f.fileno(), fcntl.LOCK_UN)


def atomic_text(path, content):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name+'.', suffix='.tmp', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            f.write(content); f.flush(); os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


def atomic_json(path, value):
    atomic_text(path, json.dumps(value, ensure_ascii=False, indent=2))


def retry_db(action, attempts=4):
    """Only use for repeatable operations with fresh connections per attempt."""
    for i in range(attempts):
        try:
            return action()
        except psycopg.OperationalError as exc:
            state = exc.sqlstate
            if state and not (state.startswith('08') or state in {'57P01','57P02','57P03'}):
                raise
            if i == attempts-1:
                raise
            delay = 5 * 2**i
            print(f'Temporary database error; retrying in {delay}s ({i+2}/{attempts})', flush=True)
            time.sleep(delay)


def url_identity(url):
    """Conservative equivalence for source counting: ignore scheme and fragment.
    Preserve path/query because they may identify genuinely different articles.
    """
    from urllib.parse import urlsplit
    if not isinstance(url,str): return None
    try:
        p=urlsplit(url.strip())
        if p.scheme not in ('http','https') or not p.hostname or p.username or p.password:
            return None
        return (p.netloc.lower(),p.path or '/',p.query)
    except ValueError:
        return None
