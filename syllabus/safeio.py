"""Safe file writes (norms N.5): timestamped UTC backup, temp file, atomic replace."""
import os
import shutil
import tempfile
from datetime import datetime, timezone


def utc_stamp():
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def backup(path, backup_dir=None):
    """Copy `path` to backup_dir/<name>.<UTC stamp>. Return the backup path or None."""
    if not os.path.exists(path):
        return None
    if backup_dir is None:
        backup_dir = os.path.join(os.path.dirname(os.path.abspath(path)), ".backups")
    os.makedirs(backup_dir, exist_ok=True)
    base = os.path.join(backup_dir, os.path.basename(path) + "." + utc_stamp())
    dest, n = base, 1
    while os.path.exists(dest):
        dest = f"{base}.{n}"
        n += 1
    shutil.copy2(path, dest)
    return dest


def safe_write(path, text, make_backup=True):
    """Write text to path: back up the old file, write a temp file, replace on success."""
    path = os.path.abspath(path)
    d = os.path.dirname(path)
    os.makedirs(d, exist_ok=True)
    bak = backup(path) if make_backup else None
    fd, tmp = tempfile.mkstemp(prefix="." + os.path.basename(path) + ".", suffix=".tmp", dir=d)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        if os.path.exists(path):
            shutil.copymode(path, tmp)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise
    return bak
