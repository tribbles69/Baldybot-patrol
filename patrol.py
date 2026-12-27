#!/usr/bin/env python3
"""BaldyBot patrol: a read-only watcher for the pages in pages.txt.

Every run it asks each wiki which pages have new revisions since the last
run, scores every new edit for signs of vandalism, and writes a report.
It never edits Wikipedia. A human (Aaron) decides what to do.

Outputs (in the repo root):
  state.json   last revision seen per page (committed back by the workflow)
  report.md    issue body, written only when something needs a look
  log.jsonl    one line per new edit, flagged or not (appended)
"""
import html
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.abspath(__file__))
UA = ("BaldyBotPatrol/1.0 (read-only personal watchlist; "
      "https://github.com/tribbles69/baldybot-patrol; User:BaldyBassist)")
OWN_ACCOUNTS = {"BaldyBassist"}
MAX_REVS_PER_PAGE = 50

# Tags MediaWiki and edit filters add that point to trouble.
BAD_TAGS = {
    "mw-blank": "page blanked",
    "mw-replace": "page content replaced",
    "mw-removed-redirect": "redirect removed",
    "mw-changed-redirect-target": "redirect target changed",
    "repeating characters": "repeating characters",
    "possible vandalism": "edit filter: possible vandalism",
    "possible BLP issue or vandalism": "edit filter: possible BLP issue",
    "references removed": "references removed",
    "section blanking": "section blanked",
    "blanking": "blanking",
    "nonsense characters": "nonsense characters",
    "possible self promotion in userspace": "self-promotion",
    "possible spam": "possible spam",
    "removal of speedy deletion templates": "deletion template removed",
    "removal of articles for deletion template": "AfD template removed",
    "shouting": "shouting",
    "emoji": "emoji",
    "possible libel or vandalism": "edit filter: possible libel",
}
SIZE_DROP_BYTES = 1000       # removal this big is always flagged
SIZE_DROP_SHARE = 0.15       # or this share of the page
NEW_ACCOUNT_EDITS = 50       # registered accounts under this count are "new"
RISK_FLAG = 0.70             # Lift Wing revert-risk at or above this is flagged
REVERT_TAGS = {"mw-manual-revert", "mw-rollback", "mw-undo"}
URL_RE = re.compile(r"https?://[^\s\]|<>}]+", re.I)


# --------------------------------------------------------------- HTTP helpers
def http_json(url, data=None, tries=4):
    body = None
    headers = {"User-Agent": UA, "Accept": "application/json"}
    if data is not None:
        body = json.dumps(data).encode()
        headers["Content-Type"] = "application/json"
    for attempt in range(tries):
        try:
            req = urllib.request.Request(url, data=body, headers=headers)
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.loads(r.read().decode("utf-8"))
        except Exception:  # noqa: BLE001
            if attempt == tries - 1:
                raise
            time.sleep(2 * (attempt + 1))


# "Try again later" answers. They arrive looking like a normal, empty reply, so
# without this check every page would look deleted and its edits would be skipped.
BUSY = {"maxlag", "ratelimited", "readonly"}


def api(wiki, tries=4, **params):
    params.update(format="json", formatversion="2", maxlag="5")
    url = f"https://{wiki}/w/api.php?" + urllib.parse.urlencode(params)
    for attempt in range(tries):
        reply = http_json(url)
        code = (reply.get("error") or {}).get("code", "")
        if code not in BUSY and not code.startswith("internal_api_error"):
            return reply
        if attempt < tries - 1:
            time.sleep(5 * (attempt + 1))
    raise RuntimeError(f"{wiki} is busy ({code})")


# ------------------------------------------------------------- MediaWiki bits
def latest_revs(wiki, titles):
    """Map each requested title -> (canonical title, lastrevid or None)."""
    out = {}
    for i in range(0, len(titles), 50):
        chunk = titles[i:i + 50]
        q = api(wiki, action="query", prop="info", redirects="1",
                titles="|".join(chunk)).get("query", {})
        alias = {}
        for n in q.get("normalized", []):
            alias[n["from"]] = n["to"]
        for r in q.get("redirects", []):
            alias[r["from"]] = r["to"]
        found = {p["title"]: p for p in q.get("pages", [])}
        for t in chunk:
            c = t
            for _ in range(3):
                c = alias.get(c, c)
            p = found.get(c)
            out[t] = (c, None if (not p or p.get("missing")) else p.get("lastrevid"))
    return out


def new_revisions(wiki, title, since_id):
    """Revisions newer than since_id, oldest first, plus the size before them."""
    q = api(wiki, action="query", prop="revisions", titles=title,
            rvprop="ids|timestamp|user|comment|size|tags|flags",
            rvlimit=str(MAX_REVS_PER_PAGE), rvendid=str(since_id)).get("query", {})
    pages = q.get("pages", [])
    revs = pages[0].get("revisions", []) if pages else []
    revs = sorted(revs, key=lambda r: r["revid"])
    before = next((r for r in revs if r["revid"] == since_id), None)
    newer = [r for r in revs if r["revid"] > since_id]
    return newer, (before["size"] if before else None)


def added_text(wiki, parent_id, rev_id, strict=False):
    """Plain text that an edit added, from the API's diff table.
    strict: raise if it can't be read, instead of returning nothing."""
    if not parent_id:
        return ""
    try:
        d = api(wiki, action="compare", fromrev=str(parent_id), torev=str(rev_id),
                prop="diff")
    except Exception:  # noqa: BLE001
        if strict:
            raise
        return ""
    return extract_added(d.get("compare", {}).get("body", ""))


def extract_added(body):
    parts = []
    for cell in re.findall(r'class="diff-addedline[^"]*"><div>(.*?)</div></td>', body, re.S):
        ins = re.findall(r"<ins[^>]*>(.*?)</ins>", cell, re.S)
        parts.extend(ins if ins else [cell])
    txt = " ".join(re.sub(r"<[^>]+>", "", p) for p in parts)
    return html.unescape(txt)


def removed_text(body):
    parts = []
    for cell in re.findall(r'class="diff-deletedline[^"]*"><div>(.*?)</div></td>', body, re.S):
        dele = re.findall(r"<del[^>]*>(.*?)</del>", cell, re.S)
        parts.extend(dele if dele else [cell])
    return html.unescape(" ".join(re.sub(r"<[^>]+>", "", p) for p in parts))


def user_info(wiki, names):
    """name -> (editcount, registration) for registered accounts."""
    info = {}
    names = [n for n in names if n]
    for i in range(0, len(names), 50):
        try:
            q = api(wiki, action="query", list="users", ususers="|".join(names[i:i + 50]),
                    usprop="editcount|registration|blockinfo").get("query", {})
        except Exception:  # noqa: BLE001
            continue
        for u in q.get("users", []):
            info[u["name"]] = u
    return info


def revert_risk(wiki, rev_id):
    lang = wiki.split(".")[0]
    if not wiki.endswith("wikipedia.org"):
        return None
    try:
        r = http_json("https://api.wikimedia.org/service/lw/inference/v1/models/"
                      "revertrisk-language-agnostic:predict",
                      data={"rev_id": rev_id, "lang": lang}, tries=2)
        return round(float(r["output"]["probabilities"]["true"]), 2)
    except Exception:  # noqa: BLE001
        return None


# ------------------------------------------------------------------- scoring
def is_ip(name):
    return bool(re.fullmatch(r"[\d.]+|[0-9a-fA-F:]+", name or ""))


def score_edit(rev, prev_size, added, watchwords, uinfo, risk):
    """Return a list of human-readable reasons this edit needs a look."""
    reasons = []
    user = rev.get("user", "")
    if rev.get("temp") or user.startswith("~"):
        reasons.append("temporary account")
    elif rev.get("anon") or is_ip(user):
        reasons.append("logged-out (IP) edit")
    else:
        u = uinfo.get(user, {})
        if u.get("blockid") or u.get("blockedby"):
            reasons.append("account is blocked")
        if u.get("editcount") is not None and u["editcount"] < NEW_ACCOUNT_EDITS:
            reasons.append(f"new account ({u['editcount']} edits)")
    is_revert = bool(REVERT_TAGS & set(rev.get("tags", [])))
    if prev_size is not None and not is_revert:
        delta = rev["size"] - prev_size
        if delta <= -SIZE_DROP_BYTES or (prev_size and -delta / prev_size >= SIZE_DROP_SHARE):
            reasons.append(f"large removal ({delta:+} bytes)")
    for t in rev.get("tags", []):
        if t in BAD_TAGS:
            reasons.append(BAD_TAGS[t])
    low = added.lower()
    hits = sorted({w for w in watchwords if w.lower() in low})
    if hits:
        reasons.append("watchword: " + ", ".join(hits))
    urls = [u for u in URL_RE.findall(added)
            if not re.search(r"(wikipedia|wikimedia|archive\.org|doi\.org|books\.google|jstor)", u)]
    if urls:
        reasons.append("adds external link: " + ", ".join(sorted(set(urls))[:3]))
    if risk is not None and risk >= RISK_FLAG:
        reasons.append(f"revert risk {risk}")
    return reasons



# ------------------------------------------------------ plain-text config
PREFIX = re.compile(r"^([a-z]{2,3}(?:\.vikidia)?):\s*(.+)$")


def wiki_domain(code):
    return f"{code}.org" if "." in code else f"{code}.wikipedia.org"


def wiki_code(domain):
    return domain[:-len(".wikipedia.org")] if domain.endswith(".wikipedia.org") \
        else domain[:-len(".org")]


def read_list(name, sections=False):
    """Read a plain-text list: one item per line, '#' lines are notes,
    '## Heading' starts a section, 'es: Title' means another wiki (default en)."""
    out, section = [], None
    path = os.path.join(ROOT, name)
    if not os.path.exists(path):
        return out
    for raw in open(path, encoding="utf-8"):
        line = raw.strip()
        if not line:
            continue
        if line.startswith("## "):
            section = line[3:].strip()
            continue
        if line.startswith("#"):
            continue
        m = PREFIX.match(line)
        wiki, text = (wiki_domain(m.group(1)), m.group(2).strip()) if m else ("en.wikipedia.org", line)
        out.append({"tab": section, "wiki": wiki, "title": text} if sections
                   else {"wiki": wiki, "text": text})
    return out


def load_pages():
    """The watch list. 'Title + word, word' only reports edits that mention a word."""
    pages = read_list("pages.txt", sections=True)
    for p in pages:
        title, _, words = p["title"].partition(" + ")
        p["title"] = title.strip()
        p["only"] = [w.strip() for w in words.split(",") if w.strip()]
    return pages


def came_back(p, wiki, canon):
    """Alert for a page that was missing and now exists again."""
    q = api(wiki, action="query", prop="revisions", titles=canon,
            rvprop="ids|timestamp|user|comment|size|tags", rvlimit="1")
    r = q["query"]["pages"][0]["revisions"][0]
    return {
        "tab": p["tab"], "wiki": wiki, "title": canon, "revid": r["revid"],
        "parentid": r.get("parentid"), "user": r.get("user", ""), "time": r["timestamp"],
        "delta": None, "comment": r.get("comment", ""), "tags": r.get("tags", []),
        "reasons": ["this page was missing and now exists (created, restored or moved); "
                    "the user shown is its latest editor"],
        "risk": None, "reverted": False, "still_live": True, "excerpt": "",
    }


def add_pages(new):
    """Append pages to pages.txt at the end of their section."""
    path = os.path.join(ROOT, "pages.txt")
    lines = open(path, encoding="utf-8").read().splitlines()
    for p in new:
        entry = p["title"] if p["wiki"] == "en.wikipedia.org" else f"{wiki_code(p['wiki'])}: {p['title']}"
        head = f"## {p['tab']}"
        if head not in lines:
            lines += ["", head]
        i = lines.index(head) + 1
        while i < len(lines) and not lines[i].startswith("## "):
            i += 1
        while i > 0 and not lines[i - 1].strip():
            i -= 1
        lines.insert(i, entry)
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")

# -------------------------------------------------------------------- main
def load_json(name, default):
    p = os.path.join(ROOT, name)
    if os.path.exists(p):
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    return default


def load_watchwords():
    return [w.strip() for w in open(os.path.join(ROOT, "watchwords.txt"), encoding="utf-8")
            if w.strip() and not w.startswith("#")]


def check(pages, state, watchwords):
    """Look for new edits since `state` (updated in place).
    Returns (flagged, routine, problems)."""
    flagged, routine, problems = [], [], []

    by_wiki = {}
    for p in pages:
        by_wiki.setdefault(p["wiki"], []).append(p)

    for wiki, plist in by_wiki.items():
        try:
            latest = latest_revs(wiki, [p["title"] for p in plist])
        except Exception as e:  # noqa: BLE001
            problems.append(f"Could not reach {wiki}: {e}")
            continue
        changed = []
        for p in plist:
            key = f"{wiki}|{p['title']}"
            canon, last = latest[p["title"]]
            if last is None:
                if state.get(key) != "missing":
                    problems.append(f"Page not found (deleted, moved or misspelt): "
                                    f"{p['title']} on {wiki}")
                state[key] = "missing"
                continue
            seen = state.get(key)
            if seen == "missing" and not p.get("only"):
                try:
                    flagged.append(came_back(p, wiki, canon))
                except Exception as e:  # noqa: BLE001
                    problems.append(f"{canon} on {wiki} exists again, but could not read it: {e}")
                    continue                # still "missing", so it tries again next time
            if not isinstance(seen, int):
                state[key] = last           # baseline, no alerts
                continue
            if last != seen:
                changed.append((p, canon, seen, last))

        all_revs = []
        for p, canon, seen, last in changed:
            try:
                revs, size_before = new_revisions(wiki, canon, seen)
            except Exception as e:  # noqa: BLE001
                problems.append(f"Could not read history of {canon}: {e}")
                continue
            prev = size_before
            for r in revs:
                all_revs.append((p, canon, r, prev, last))
                prev = r["size"]
            state[f"{wiki}|{p['title']}"] = last

        uinfo = user_info(wiki, sorted({r.get("user", "") for _, _, r, _, _ in all_revs
                                        if not r.get("temp") and not r.get("anon")
                                        and not is_ip(r.get("user", ""))}))
        unread = set()
        for p, canon, r, prev, last in all_revs:
            user = r.get("user", "")
            if p.get("only"):
                key = f"{wiki}|{p['title']}"
                if key in unread or user in OWN_ACCOUNTS:
                    continue
                try:
                    added = added_text(wiki, r.get("parentid"), r["revid"], strict=True)
                except Exception as e:  # noqa: BLE001
                    problems.append(f"Could not read an edit to {canon}: {e}")
                    state[key] = r["parentid"]      # pick up from here next time
                    unread.add(key)
                    continue
                # a reply's summary names its section, so replies are caught too
                text = (added + " " + r.get("comment", "")).lower()
                mentions = [w for w in p["only"] if w.lower() in text]
                if not mentions:
                    continue
                risk = None
                reasons = ["mentions " + ", ".join(mentions)]
            elif user in OWN_ACCOUNTS:
                reasons = []
                added = ""
                risk = None
            else:
                added = added_text(wiki, r.get("parentid"), r["revid"])
                risk = revert_risk(wiki, r["revid"])
                reasons = score_edit(r, prev, added, watchwords, uinfo, risk)
            entry = {
                "tab": p["tab"], "wiki": wiki, "title": canon, "revid": r["revid"],
                "parentid": r.get("parentid"), "user": user, "time": r["timestamp"],
                "delta": (r["size"] - prev) if prev is not None else None,
                "comment": r.get("comment", ""), "tags": r.get("tags", []),
                "reasons": reasons, "risk": risk,
                "reverted": "mw-reverted" in r.get("tags", []),
                "still_live": r["revid"] == last,
                "excerpt": added[:300],
            }
            (flagged if reasons else routine).append(entry)
    return flagged, routine, problems


def main():
    pages = load_pages()
    state = load_json("state.json", {})
    first_run = not state
    flagged, routine, problems = check(pages, state, load_watchwords())

    with open(os.path.join(ROOT, "state.json"), "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=0, sort_keys=True)
    with open(os.path.join(ROOT, "log.jsonl"), "a", encoding="utf-8") as f:
        for e in flagged + routine:
            f.write(json.dumps(e, ensure_ascii=False) + "\n")

    report = build_report(flagged, routine, problems, first_run, len(pages))
    out = os.path.join(ROOT, "report.md")
    if report:
        with open(out, "w", encoding="utf-8") as f:
            f.write(report)
    elif os.path.exists(out):
        os.remove(out)
    print(f"pages={len(pages)} flagged={len(flagged)} routine={len(routine)} "
          f"problems={len(problems)} first_run={first_run}")
    gh_out = os.environ.get("GITHUB_OUTPUT")
    if gh_out:
        with open(gh_out, "a") as f:
            f.write(f"flagged={len(flagged)}\nproblems={len(problems)}\n")
            f.write(f"title=Patrol: {len(flagged)} edit(s) to check, "
                    f"{datetime.now(timezone.utc):%d %b %H:%M} UTC\n")
    return 0


def link(e):
    base = f"https://{e['wiki']}/w/index.php"
    t = urllib.parse.quote(e["title"].replace(" ", "_"))
    return (f"[diff]({base}?diff={e['revid']}&oldid={e['parentid']}) · "
            f"[history]({base}?title={t}&action=history)")


def build_report(flagged, routine, problems, first_run, n_pages):
    if not flagged and not problems:
        return ""
    lines = []
    if first_run:
        lines.append(f"First run: baseline taken for {n_pages} pages. "
                     "Alerts start from the next run.\n")
    if flagged:
        lines.append(f"## {len(flagged)} edit(s) to check\n")
        for e in sorted(flagged, key=lambda x: (not x["still_live"], x["tab"], x["time"])):
            status = ("**STILL LIVE**" if e["still_live"] and not e["reverted"]
                      else "already reverted" if e["reverted"] else "later edits since")
            d = f"{e['delta']:+}" if e["delta"] is not None else "?"
            lines.append(f"### {e['title']} ({e['tab']}, {e['wiki'].split('.')[0]})")
            lines.append(f"- {e['time'].replace('T', ' ').rstrip('Z')} UTC by "
                         f"`{e['user']}`, {d} bytes, {status}")
            lines.append(f"- Why: {'; '.join(e['reasons'])}")
            if e["comment"]:
                lines.append(f"- Summary: \"{e['comment'][:150]}\"")
            if e["excerpt"].strip():
                ex = " ".join(e["excerpt"].split())[:240].replace("`", "'")
                lines.append(f"- Added: `{ex}`")
            lines.append(f"- {link(e)}\n")
    if problems:
        lines.append("## Bot problems\n")
        lines += [f"- {p}" for p in problems]
        lines.append("")
    if routine:
        lines.append(f"<details><summary>{len(routine)} routine edit(s), not flagged</summary>\n")
        for e in routine:
            d = f"{e['delta']:+}" if e["delta"] is not None else "?"
            lines.append(f"- {e['title']}: `{e['user']}` {d} — {e['comment'][:80]} ({link(e)})")
        lines.append("\n</details>\n")
    lines.append("\n_Read-only bot. It never edits Wikipedia; every revert is your call._")
    return "\n".join(lines)


if __name__ == "__main__":
    sys.exit(main())
