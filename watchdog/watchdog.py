#!/usr/bin/env python3
"""Site watchdog: checks that Aaron's own sites are up and nothing on them is broken.

Reads sites.txt. For each site it opens the front page, checks the expected words
are there, then walks every link inside the site. One issue (label `sites`) is open
per site with a problem: updated if the problem changes, closed when it's fixed.
It only ever reads the sites.

  python watchdog/watchdog.py            check, and open / update / close issues
  python watchdog/watchdog.py --dry-run  check and print, touch nothing
"""
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.environ.get("GITHUB_REPOSITORY", "tribbles69/baldybot-patrol")
OWNER = REPO.split("/")[0]
UA = "SiteWatchdog/1.0 (checks its owner's own sites)"
MAX_URLS = 400          # per site
RETRY_WAIT = 20         # seconds before a failure is believed
PAUSE = 0.1
NOT_HTML = (".js", ".mjs", ".css", ".json", ".png", ".jpg", ".jpeg", ".gif", ".webp",
            ".svg", ".ico", ".pdf", ".docx", ".epub", ".webmanifest", ".woff2", ".txt", ".md")
SKIP_REL = {"canonical", "alternate", "preconnect", "dns-prefetch"}


class Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.found, self.base = [], None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "base" and a.get("href"):
            self.base = self.base or a["href"]
        elif tag in ("a", "area") and a.get("href"):
            self.found.append(a["href"])
        elif tag == "link" and a.get("href"):
            if not SKIP_REL & set((a.get("rel") or "").lower().split()):
                self.found.append(a["href"])
        elif tag in ("img", "script", "source", "iframe", "video", "audio") and a.get("src"):
            self.found.append(a["src"])


def links_in(html, url):
    p = Links()
    p.feed(html)
    base = urllib.parse.urljoin(url, p.base) if p.base else url
    out = []
    for h in p.found:
        try:
            u = urllib.parse.urldefrag(urllib.parse.urljoin(base, h.strip()))[0]
            if urllib.parse.urlsplit(u).scheme in ("http", "https") and u not in out:
                out.append(u)
        except ValueError:
            continue
    return out


def fetch(url):
    """(problem or None, content type, text). Text only for HTML."""
    safe = urllib.parse.quote(url, safe="%/:=&?~#+!$,;'@()*[]")
    try:
        req = urllib.request.Request(safe, headers={"User-Agent": UA, "Cache-Control": "no-cache"})
        with urllib.request.urlopen(req, timeout=30) as r:
            kind = r.headers.get_content_type()
            body = r.read()
    except urllib.error.HTTPError as e:
        return ("not found (404)" if e.code == 404 else f"error {e.code}"), "", ""
    except Exception as e:  # noqa: BLE001
        return f"did not load ({getattr(e, 'reason', e)})", "", ""
    path = urllib.parse.urlsplit(url).path.lower()
    if kind == "text/html" and path.endswith(NOT_HTML):
        # Some hosts answer a missing file with the front page and a cheerful 200.
        return "missing (a web page came back instead of the file)", kind, ""
    if not body:
        return "empty", kind, ""
    return None, kind, body.decode("utf-8", "replace") if kind == "text/html" else ""


def fetch_twice(url):
    res = fetch(url)
    if res[0]:
        time.sleep(RETRY_WAIT if not res[0].startswith(("not found", "missing")) else 2)
        res = fetch(url)
    return res


def host(url):
    return urllib.parse.urlsplit(url).netloc.lower()


def check_site(name, start, words, hosts):
    """List of problems, in plain English."""
    problem, _, html = fetch_twice(start)
    if problem:
        return [f"**The site is down.** {start} {problem}"]
    out = []
    if words and words.lower() not in html.lower():
        out.append(f"The front page loads, but \"{words}\" isn't on it any more: {start}")
    seen, queue = {start}, [(u, start) for u in links_in(html, start)]
    while queue and len(seen) < MAX_URLS:
        url, came_from = queue.pop(0)
        # Only our own hosts. Pages outside this site are checked but not walked.
        if url in seen or host(url) not in hosts:
            continue
        seen.add(url)
        time.sleep(PAUSE)
        problem, _, html = fetch_twice(url)
        if problem:
            out.append(f"{url} {problem}, linked from {came_from}")
        elif html and url.startswith(start):
            queue += [(u, url) for u in links_in(html, url)]
    if queue and len(seen) >= MAX_URLS:
        print(f"  {name}: stopped after {MAX_URLS} addresses")
    print(f"  {name}: {len(seen)} addresses checked, {len(out)} problem(s)")
    return out


def load_sites():
    out = []
    for raw in open(os.path.join(HERE, "sites.txt"), encoding="utf-8"):
        line = raw.strip()
        if line and not line.startswith("#"):
            name, url, words = ([p.strip() for p in line.split("|")] + ["", ""])[:3]
            out.append((name, url, words))
    return out


# ------------------------------------------------------------------ issues
def gh(path, method="GET", fields=()):
    cmd = ["gh", "api", f"repos/{REPO}/{path}", "-X", method]
    for k, v in fields:
        cmd += ["-f", f"{k}={v}"]
    return json.loads(subprocess.run(cmd, check=True, capture_output=True, text=True).stdout)


def title_for(name):
    return f"Site problem: {name}"


def body_for(name, problems):
    shown = "\n".join(f"- {p}" for p in problems[:30])
    more = f"\n- ...and {len(problems) - 30} more" if len(problems) > 30 else ""
    return (f"{shown}{more}\n\n_This closes by itself once {name} is fixed._\n\ncc @{OWNER}")


def update_issues(results, open_issues):
    """results: {name: [problems]}. One open issue per site that has a problem."""
    by_title = {i["title"]: i for i in open_issues if "pull_request" not in i}
    for name, problems in results.items():
        issue = by_title.get(title_for(name))
        body = body_for(name, problems)
        if problems and not issue:
            gh("issues", "POST", [("title", title_for(name)), ("body", body), ("labels[]", "sites")])
        elif problems and (issue["body"] or "").replace("\r\n", "\n").strip() != body.strip():
            gh(f"issues/{issue['number']}", "PATCH", [("body", body)])
        elif not problems and issue:
            gh(f"issues/{issue['number']}/comments", "POST",
               [("body", f"{name} is fine again: everything loads.")])
            gh(f"issues/{issue['number']}", "PATCH",
               [("state", "closed"), ("state_reason", "completed")])


def main(dry=False):
    sites = load_sites()
    hosts = {host(u) for _, u, _ in sites}
    results = {n: check_site(n, u, w, hosts) for n, u, w in sites}
    for name, problems in results.items():
        for p in problems:
            print(f"{name}: {p}")
    if not dry:
        update_issues(results, gh("issues?state=open&labels=sites&per_page=100"))
    return 0


if __name__ == "__main__":
    sys.exit(main("--dry-run" in sys.argv))
