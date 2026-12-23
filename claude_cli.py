"""The Claude Code CLI on this PC (the user's own plan, no API key), shared by the jobs that ask Claude to read emails:
deadlines.py (bills, returns, appointments), vat_invoices.py (is this a VAT invoice?) and purchases.py (order emails).

These constants lived in chat.py until the dashboard chat orb was archived (30 Oct 2026).
"""
import json
import shutil
import subprocess
import time

NO_WINDOW = 0x08000000
CLAUDE = shutil.which("claude.cmd") or shutil.which("claude") or "claude"
SIGNED_OUT = "The Claude CLI on the PC is signed out: run  claude auth login  in a terminal"

_status = {"at": 0.0, "ok": None}


def signed_in(max_age=300):
    """True when `claude auth status` says logged in (cached for 5 minutes). None when it couldn't be checked."""
    if time.time() - _status["at"] < max_age and _status["ok"] is not None:
        return _status["ok"]
    try:
        r = subprocess.run([CLAUDE, "auth", "status"], capture_output=True, text=True, timeout=60, creationflags=NO_WINDOW)
        ok = bool(json.loads(r.stdout or "{}").get("loggedIn"))
    except Exception:
        return None
    _status.update(at=time.time(), ok=ok)
    return ok
