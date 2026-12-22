#!/usr/bin/env python3
"""BaldyBot tidy: closes patrol alerts that have already been dealt with.

Runs at the end of every patrol. An open `patrol` issue is closed only when
every edit it flagged is BOTH
  - reverted (Wikipedia has tagged it mw-reverted), and
  - by an account or IP that is blocked from the whole wiki right now.
If anything is missing, hidden or unclear, the issue stays open. An issue that
Aaron reopens is left alone after that. Like the rest of the bot, this only
reads Wikipedia; the only thing it changes is issues in this repo.

  python tidy.py            close what can be closed
  python tidy.py --dry-run  say what it would do, change nothing
"""
import json
import os
import re
import subprocess
import sys

import patrol

REPO = os.environ.get("GITHUB_REPOSITORY", "tribbles69/baldybot-patrol")
MARK = "<!-- baldybot-tidy -->"
COUNT = re.compile(r"^## (\d+) edit\(s\) to check$", re.M)
DIFF = re.compile(r"^- \[diff\]\(https://([a-z0-9.-]+)/w/index\.php\?diff=(\d+)&", re.M)


def gh(path, method="GET", **fields):
    cmd = ["gh", "api", f"repos/{REPO}/{path}", "-X", method]
    for k, v in fields.items():
        cmd += ["-f", f"{k}={v}"]
    return json.loads(subprocess.run(cmd, check=True, capture_output=True, text=True).stdout)


def flagged_edits(body):
    """[(wiki, revid)] for the flagged edits, or None if the issue isn't one
    this script fully understands (bot problems, or counts that don't match)."""
    body = (body or "").replace("\r\n", "\n")
    count = COUNT.search(body)
    if not count or re.search(r"^## Bot problems", body, re.M):
        return None
    top = body.split("<details>")[0]
    edits = [(w, int(r)) for w, r in DIFF.findall(top)]
    return edits if edits and len(edits) == int(count.group(1)) else None


def is_blocked(wiki, user):
    """True only for a block that covers the whole wiki."""
    if patrol.is_ip(user):
        q = patrol.api(wiki, action="query", list="blocks", bkip=user,
                       bkprop="id|flags").get("query", {})
        return any(not b.get("partial") for b in q.get("blocks", []))
    q = patrol.api(wiki, action="query", list="users", ususers=user,
                   usprop="blockinfo").get("query", {})
    return any(u.get("blockid") and not u.get("blockpartial") for u in q.get("users", []))


def unsettled(edits):
    """(reason it can't be closed or None, [users])."""
    users = []
    for wiki, revid in edits:
        q = patrol.api(wiki, action="query", prop="revisions", revids=str(revid),
                       rvprop="ids|user|tags").get("query", {})
        revs = [r for p in q.get("pages", []) for r in p.get("revisions", [])
                if r.get("revid") == revid]
        if not revs or not revs[0].get("user"):
            return f"edit {revid} is deleted or hidden", users
        if "mw-reverted" not in revs[0].get("tags", []):
            return f"edit {revid} is not reverted", users
        user = revs[0]["user"]
        if not is_blocked(wiki, user):
            return f"{user} is not blocked", users
        if user not in users:
            users.append(user)
    return None, users


def main(dry=False):
    closed = 0
    for issue in gh("issues?state=open&labels=patrol&per_page=100"):
        n = issue["number"]
        if "pull_request" in issue:
            continue
        edits = flagged_edits(issue["body"])
        if edits is None:
            print(f"#{n}: left open, not a plain list of flagged edits")
            continue
        try:
            why, users = unsettled(edits)
            if why:
                print(f"#{n}: left open, {why}")
                continue
            if any(MARK in (c["body"] or "") for c in gh(f"issues/{n}/comments?per_page=100")):
                print(f"#{n}: left open, it was reopened by hand")
                continue
            if not dry:
                names = ", ".join(f"`{u}`" for u in users)
                gh(f"issues/{n}/comments", "POST",
                   body=f"Closed by BaldyBot: every flagged edit has been reverted and "
                        f"{names} blocked. Nothing for you to do. Reopen this if you want "
                        f"to keep it; I won't close it again.\n\n{MARK}")
                gh(f"issues/{n}", "PATCH", state="closed", state_reason="completed")
            closed += 1
            print(f"#{n}: {'would close' if dry else 'closed'}")
        except Exception as e:  # noqa: BLE001  (try again on the next run)
            print(f"#{n}: left open, check failed: {e}")
    print(f"closed={closed}")
    return 0


if __name__ == "__main__":
    sys.exit(main("--dry-run" in sys.argv))
