"""Windows notification every 2 hours in the daytime: "time to check your Discord leads".

Run by the Task Scheduler task "Discord Leads Reminder" every 2 hours from 07:00 to 23:00 (user, 20 Oct 2026:
leads were going out of stock between the old 6-hourly reminders).
Skipped if a check already happened in the last 2 hours, and during quiet hours (00:00-07:00).
"""
import json
import subprocess
from datetime import datetime
from pathlib import Path
from xml.sax.saxutils import escape

ROOT = Path(__file__).parent
NO_WINDOW = 0x08000000
APP_ID = r"{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe"
DASHBOARD = "http://127.0.0.1:8765/"


def last_check():
    try:
        d = json.loads((ROOT / "discord_leads.json").read_text(encoding="utf-8"))
        return datetime.fromisoformat(d["lastCheck"])
    except Exception:
        return None


def toast(title, body, link=None, buttons=()):
    """Clicking the pop-up opens `link` (the dashboard when the caller has no better page, 14 Nov 2026: clicks did
    nothing before); `buttons` are extra (label, url) pairs shown next to Dismiss. True if Windows took it."""
    attr = lambda s: escape(s, {"'": "&apos;", '"': "&quot;"})
    acts = "".join(f"<action content='{attr(label)}' arguments='{attr(url)}' activationType='protocol'/>" for label, url in buttons)
    xml = (f"<toast scenario='reminder' activationType='protocol' launch='{attr(link or DASHBOARD)}'><visual>"
           f"<binding template='ToastGeneric'><text>{title}</text><text>{body}</text></binding></visual>"
           f"<actions>{acts}<action content='Dismiss' arguments='dismiss' activationType='system'/></actions></toast>")
    ps = f"""
[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null
[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null
$x = New-Object Windows.Data.Xml.Dom.XmlDocument
$x.LoadXml(@'
{xml}
'@)
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('{APP_ID}').Show([Windows.UI.Notifications.ToastNotification]::new($x))
"""
    return subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], creationflags=NO_WINDOW,
                          timeout=60).returncode == 0


def main():
    now = datetime.now()
    if now.hour < 7:
        return  # quiet hours
    lc = last_check()
    if lc and (now - lc).total_seconds() < 105 * 60:
        return  # checked recently
    ago = ""
    if lc:
        h = int((now - lc).total_seconds() // 3600)
        ago = f"Last check {h // 24} days ago. " if h >= 48 else f"Last check {h}h ago. "
    toast("🔎 Time to check Discord leads", f"{ago}Tell Claude: \"check dc\"")


if __name__ == "__main__":
    main()
