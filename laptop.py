#!/usr/bin/env python3
"""BaldyBot on the laptop: the hourly patrol's check, run every minute.

Uses the same pages, watchwords and rules as patrol.py. A flagged edit that is
still live pops up as a Windows notification; clicking it opens the diff.
Read-only: it never edits Wikipedia and never writes to GitHub.

  python laptop.py --install   start now, and every time Windows starts
  python laptop.py --stop      stop, and don't start with Windows
  python laptop.py --feed      watch it work, live (closing this doesn't stop the bot)
  python laptop.py --once      one check, printed here
  python laptop.py             keep checking until stopped
"""
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
from datetime import datetime
from xml.sax.saxutils import escape, quoteattr

import patrol

HOME = os.path.join(patrol.ROOT, ".laptop")
LOCK_PORT = 47613            # held while running, so only one copy ever runs
MAX_POPUPS = 3               # more than this at once becomes one summary
PULL_EVERY = 3600            # seconds between watch-list updates
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def home(name):
    return os.path.join(HOME, name)


def note(text, name="bot.log"):
    path = home(name)
    if os.path.exists(path) and os.path.getsize(path) > 1_000_000:
        os.replace(path, path + ".old")
    with open(path, "a", encoding="utf-8") as f:
        f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S}  {text}\n")


# --------------------------------------------------------------- Windows bits
def powershell(script, **env):
    """Values go in as environment variables, never as part of the script,
    so text from Wikipedia can't be run as a command."""
    return subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
        env={**os.environ, **env}, creationflags=NO_WINDOW,
        capture_output=True, text=True, timeout=30, check=True)


TOAST = r"""
$ErrorActionPreference = 'Stop'
[void][Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime]
[void][Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime]
$x = New-Object Windows.Data.Xml.Dom.XmlDocument
$x.LoadXml($env:BALDY_TOAST)
$t = New-Object Windows.UI.Notifications.ToastNotification $x
$id = '{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe'
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($id).Show($t)
"""


def clean(text, limit):
    """One line, no control characters (they would break the pop-up)."""
    return " ".join(re.sub(r"[\x00-\x1f\x7f-\x9f\ud800-\udfff\ufffe\uffff]", " ", text).split())[:limit]


def toast_xml(title, lines, url=None):
    link = f' activationType="protocol" launch={quoteattr(url)}' if url else ""
    texts = "".join(f"<text>{escape(clean(t, 200))}</text>" for t in [title, *lines[:2]])
    return (f'<toast duration="long"{link}><visual><binding template="ToastGeneric">'
            f"{texts}</binding></visual></toast>")


def popup(title, lines, url=None):
    if os.name != "nt":
        print("POPUP", title, *lines, url or "", sep=" | ")
        return
    try:
        powershell(TOAST, BALDY_TOAST=toast_xml(title, lines, url))
    except Exception as e:  # noqa: BLE001
        note(f"pop-up failed: {e} {getattr(e, 'stderr', '') or ''}")


# ----------------------------------------------------------------- one check
def diff_url(e):
    return f"https://{e['wiki']}/w/index.php?diff={e['revid']}&oldid={e['parentid']}"


def minutes():
    try:
        with open(os.path.join(patrol.ROOT, "laptop.txt"), encoding="utf-8") as f:
            m = re.search(r"^\s*minutes\s*:\s*(\d+)", f.read(), re.M)
        return max(1, int(m.group(1)))
    except Exception:  # noqa: BLE001
        return 1


def load_state():
    try:
        with open(home("state.json"), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_state(state):
    with open(home("state.json.new"), "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=0, sort_keys=True)
    os.replace(home("state.json.new"), home("state.json"))


def announce(flagged):
    for e in flagged:
        note(f"{e['title']} ({e['wiki']}) by {e['user']}: {'; '.join(e['reasons'])}  "
             f"{diff_url(e)}", "alerts.txt")
    live = [e for e in flagged if e["still_live"] and not e["reverted"]]
    if len(live) > MAX_POPUPS:
        names = ", ".join(dict.fromkeys(e["title"] for e in live))
        popup(f"{len(live)} edits to check", [names, "Click for the list"],
              "https://github.com/tribbles69/baldybot-patrol/issues"
              if os.name != "nt" else "file:///" + home("alerts.txt").replace("\\", "/"))
        return
    for e in live:
        size = f" ({e['delta']:+} bytes)" if e["delta"] is not None else ""
        popup(f"{e['title']} ({e['wiki'].split('.')[0]})",
              [f"{e['user']}{size}: {'; '.join(e['reasons'])}",
               e["excerpt"].strip() or e["comment"] or "Click to see the edit"],
              diff_url(e))


# ----------------------------------------------------------------- live feed
def feed(flagged, routine, problems, n_pages):
    """Leave a record for the --feed window. Must never upset the patrol itself."""
    try:
        for e in sorted(flagged + routine, key=lambda e: e["time"]):
            size = f" ({e['delta']:+} bytes)" if e["delta"] is not None else ""
            what = f"{e['title']} ({e['wiki'].split('.')[0]}) by {e['user']}{size}"
            if e["reasons"]:
                gone = "" if e["still_live"] and not e["reverted"] else " [already changed since]"
                note(clean(f"FLAG   {what}: {'; '.join(e['reasons'])}{gone}", 400), "feed.txt")
                note(f"       {diff_url(e)}", "feed.txt")
            else:
                note(clean(f"ok     {what}", 400), "feed.txt")
        for p in problems:
            note(clean(f"ERROR  {p}", 400), "feed.txt")
        with open(home("status.txt"), "w", encoding="utf-8") as f:
            f.write(f"{time.time():.0f} {n_pages}")
    except OSError as e:
        note(f"live feed: {e}")


def status_line():
    try:
        with open(home("status.txt"), encoding="utf-8") as f:
            when, n = f.read().split()
        when = int(when)
    except (OSError, ValueError):
        return "Waiting for BaldyBot's first check..."
    at = f"{datetime.fromtimestamp(when):%H:%M:%S}"
    if time.time() - when > minutes() * 60 + 180:
        return f"No check since {at}. If this stays, run Set up BaldyBot again."
    return f"Last check {at}, {n} pages. Watching..."


def read_feed(pos):
    """Whole lines added to the feed since byte `pos`, and the new position."""
    try:
        with open(home("feed.txt"), "rb") as f:
            if f.seek(0, 2) < pos:       # the log was rolled over
                pos = 0
            f.seek(pos)
            data = f.read()
    except OSError:
        return [], pos
    data = data[:data.rfind(b"\n") + 1]
    return data.decode("utf-8", "replace").splitlines(), pos + len(data)


def paint(line):
    kind = (line.split() + [""] * 3)[2]      # date, time, then the kind
    colour = {"FLAG": "1;91", "ERROR": "93", "ok": "90"}.get(kind, "96")
    return f"\x1b[{colour}m{line}\x1b[0m"


def watch():
    if os.name == "nt":
        os.system("title BaldyBot live feed")    # also switches colours on
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    print("BaldyBot live feed. Closing this window doesn't stop the bot.\n")
    lines, pos = read_feed(0)
    lines = lines[-30:]
    try:
        while True:
            print("\r\x1b[K", end="")
            for line in lines:
                print(paint(line))
            width = shutil.get_terminal_size().columns - 1
            print(status_line()[:width], end="", flush=True)
            time.sleep(1)
            lines, pos = read_feed(pos)
    except KeyboardInterrupt:
        print()


def run_once():
    state = load_state()
    pages = patrol.load_pages()
    flagged, routine, problems = patrol.check(pages, state, patrol.load_watchwords())
    save_state(state)
    announce(flagged)
    feed(flagged, routine, problems, len(pages))
    for p in problems:       # usually just the wifi dropping, so logged, not popped up
        note(p)
    return len(pages), flagged, routine, problems


def update_lists():
    """Fetch the latest watch list, if this folder came from `git clone`."""
    if not os.path.isdir(os.path.join(patrol.ROOT, ".git")):
        return
    try:
        subprocess.run(["git", "pull", "--ff-only", "--quiet"], cwd=patrol.ROOT, check=True,
                       env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never"},
                       creationflags=NO_WINDOW, capture_output=True, text=True, timeout=120)
    except Exception as e:  # noqa: BLE001
        note(f"could not update the watch list: {e} {getattr(e, 'stderr', '') or ''}")


# ------------------------------------------------------------- run, start, stop
def take_lock():
    s = socket.socket()
    if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
        s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    try:
        s.bind(("127.0.0.1", LOCK_PORT))
        return s
    except OSError:
        s.close()
        return None


def loop():
    lock = take_lock()
    if not lock:
        print("BaldyBot is already running.")
        return
    if os.path.exists(home("stop")):
        os.remove(home("stop"))
    note("started")
    greeted, pulled = False, 0.0
    while True:
        if time.time() - pulled > PULL_EVERY:
            update_lists()
            pulled = time.time()
        begun = time.time()
        try:
            n, *_ = run_once()
            if not greeted and load_state():
                popup("BaldyBot is on patrol", [f"Watching {n} pages, every {minutes()} min"])
                greeted = True
        except Exception as e:  # noqa: BLE001  (never die over one bad check)
            note(f"check failed: {e!r}")
        while time.time() - begun < minutes() * 60:
            if os.path.exists(home("stop")):
                os.remove(home("stop"))
                note("stopped")
                lock.close()
                return
            time.sleep(1)


SHORTCUT = r"""
$ErrorActionPreference = 'Stop'
$p = Join-Path ([Environment]::GetFolderPath('Startup')) 'BaldyBot.lnk'
if ($env:BALDY_REMOVE) { if (Test-Path -LiteralPath $p) { Remove-Item -LiteralPath $p } ; exit 0 }
$s = (New-Object -ComObject WScript.Shell).CreateShortcut($p)
$s.TargetPath = $env:BALDY_PY
$s.Arguments = '"' + $env:BALDY_SCRIPT + '"'
$s.WorkingDirectory = $env:BALDY_DIR
$s.Save()
"""


def install():
    pyw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    script = os.path.join(patrol.ROOT, "laptop.py")
    powershell(SHORTCUT, BALDY_PY=pyw, BALDY_SCRIPT=script, BALDY_DIR=patrol.ROOT)
    subprocess.Popen([pyw, script], cwd=patrol.ROOT, close_fds=True)
    print("BaldyBot is running and will start with Windows.")
    print("A 'BaldyBot is on patrol' notification should appear within a minute or so.")


def stop():
    if os.name == "nt":
        powershell(SHORTCUT, BALDY_REMOVE="1")
    lock = take_lock()
    if lock:
        lock.close()
        print("BaldyBot wasn't running. It won't start with Windows.")
        return
    open(home("stop"), "w").close()
    print("BaldyBot will stop once it finishes its current check. It won't start with Windows.")


def main(args):
    os.makedirs(HOME, exist_ok=True)
    if "--install" in args:
        install()
    elif "--stop" in args:
        stop()
    elif "--feed" in args:
        watch()
    elif "--once" in args:
        n, flagged, routine, problems = run_once()
        print(f"pages={n} flagged={len(flagged)} routine={len(routine)} problems={len(problems)}")
        print("\n".join(problems))
    else:
        loop()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
