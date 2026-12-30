"""Audio uploaded from the browser in chunks, saved next to the sessions on the Pi."""
import os
import re
import threading

NAME_RE = re.compile(r"elron1115_[0-9A-Za-z-]{1,60}\.(webm|ogg|m4a)")
MAX_CHUNK = 4 * 1024 * 1024
_lock = threading.Lock()


def path(outdir, name):
    """Full path for a plain audio filename, or None."""
    if not NAME_RE.fullmatch(name):
        return None
    full = os.path.join(outdir, name)
    return None if os.path.islink(full) else full


def save_chunk(full, offset, data):
    """Write data at byte `offset`; safe to repeat. False if earlier bytes are missing."""
    with _lock:
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with os.fdopen(os.open(full, os.O_RDWR | os.O_CREAT, 0o644), "r+b") as f:
            if f.seek(0, os.SEEK_END) < offset:
                return False
            f.seek(offset)
            f.write(data)
            f.truncate()
            f.flush()
            os.fsync(f.fileno())
    return True
