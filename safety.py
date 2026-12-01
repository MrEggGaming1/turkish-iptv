"""Update safety net, app side (the other half is pi/guard.sh, which runs before every start of the app).

After an update the updater calls mark_pending(). The guard counts the starts that follow; the app calls confirm()
once it has run fine for a minute, which ends the probation. If the new version keeps failing, the guard puts the
previous version back and leaves a note that take_rollback_note() reads on the next start."""
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import db

APP_DIR = Path(__file__).resolve().parent
ROOT = Path(os.environ.get("XTV_ROOT", "/opt/xtream-tv"))
GUARD_CALL_ANCHOR = "cd /opt/xtream-tv/app"  # the line of run-kiosk.sh the guard call goes in front of


def _mark():
    return db.data_dir() / "update-pending"


def _note():
    return db.data_dir() / "update-rolled-back"


def _one_line(value):
    return str(value or "").replace("\r", " ").replace("\n", " ").strip()


def _write_atomic(path, text):
    tmp = Path(str(path) + f".tmp.{os.getpid()}")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def _read_pairs(path):
    out = {}
    for line in Path(path).read_text(encoding="utf-8", errors="replace").splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip()
    return out


# ------------------------------------------------------------------ update probation
def mark_pending(to_ref, to_label, from_ref, from_label, req_changed=False):
    """An update was just installed: from now on the guard watches the next starts."""
    try:
        _write_atomic(_mark(), "\n".join([
            f"to_ref={_one_line(to_ref)}", f"to_label={_one_line(to_label)}",
            f"from_ref={_one_line(from_ref)}", f"from_label={_one_line(from_label)}",
            f"req_changed={1 if req_changed else 0}", "tries=0", f"time={int(time.time())}", ""]))
    except OSError:
        pass  # the update itself is fine; it just won't have the automatic undo


def clear_pending():
    try:
        _mark().unlink()
    except OSError:
        pass


def pending():
    return _mark().exists()


def confirm():
    """The app has run fine for a minute: the update is good. Returns True if one was on probation."""
    was = pending()
    clear_pending()
    return was


def take_rollback_note():
    """If the guard undid an update, return its details once (and forget them), else None."""
    note = _note()
    if not note.exists():
        return None
    try:
        data = _read_pairs(note)
    except OSError:
        data = {}
    try:
        note.unlink()
    except OSError:
        pass
    return data or None


# ------------------------------------------------------------------ installing the guard on a Pi that has none
def _guard_version(path):
    try:
        m = re.search(r"GUARD_VERSION=(\d+)", Path(path).read_text(encoding="utf-8", errors="replace"))
        return int(m.group(1)) if m else 0
    except OSError:
        return 0


def _bash_ok(path):
    try:
        return subprocess.run(["bash", "-n", str(path)], capture_output=True, timeout=15).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def ensure_guard(root=None, app_dir=None):
    """Make sure the guard script is installed and run-kiosk.sh calls it. Meant for a Pi installed before the
    safety net existed, and only called by a version that has just proved it starts. Never raises.
    Returns "ok", "already" or "skipped: <why>"."""
    try:
        root, app_dir = Path(root or ROOT), Path(app_dir or APP_DIR)
        if os.environ.get("XTREAMTV_KIOSK") != "1" and root == ROOT:
            return "skipped: not the Raspberry Pi kiosk"
        src, dst, launcher = app_dir / "pi" / "guard.sh", root / "guard.sh", root / "run-kiosk.sh"
        if not src.is_file() or not launcher.is_file():
            return "skipped: files not found"
        if not (os.access(root, os.W_OK) and os.access(launcher, os.W_OK)):
            return "skipped: no permission to change the launcher"
        changed = False
        if _guard_version(dst) != _guard_version(src) or not dst.is_file():
            if not _bash_ok(src):
                return "skipped: the guard script in this version is not valid"
            fd, tmp = tempfile.mkstemp(dir=str(root), prefix=".guard-")
            os.close(fd)
            Path(tmp).write_bytes(src.read_bytes())
            os.chmod(tmp, 0o755)
            os.replace(tmp, dst)
            changed = True
        text = launcher.read_text(encoding="utf-8")
        if "guard.sh" not in text:
            lines = text.splitlines(keepends=True)
            hits = [i for i, ln in enumerate(lines) if ln.strip() == GUARD_CALL_ANCHOR]
            if len(hits) != 1 or not any(ln.lstrip().startswith("exec ") for ln in lines):
                return "skipped: the launcher has been customised"
            lines.insert(hits[0], f'[ -x "{root}/guard.sh" ] && "{root}/guard.sh" || true\n')
            new = "".join(lines)
            fd, tmp = tempfile.mkstemp(dir=str(root), prefix=".launcher-")
            os.close(fd)
            Path(tmp).write_text(new, encoding="utf-8")
            if not _bash_ok(tmp):
                os.unlink(tmp)
                return "skipped: the changed launcher did not pass its check"
            backup = root / "run-kiosk.sh.before-guard"
            if not backup.exists():
                backup.write_text(text, encoding="utf-8")
            os.chmod(tmp, os.stat(launcher).st_mode & 0o777)
            os.replace(tmp, launcher)
            changed = True
        return "ok" if changed else "already"
    except Exception as e:  # noqa - this must never take the app down
        return f"skipped: {e}"
