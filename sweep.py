#!/usr/bin/env python3
"""BaldyBot deep sweep (read-only). Run by daily.py once a day.

Settings come from deep-sweep.txt (four sections):
  Accounts  every edit by these accounts on ANY Wikimedia wiki, plus blocks,
            global locks and the account turning up on a new wiki
  Links     pages on the listed wikis that newly link to these domains
  Names     pages on the listed wikis that newly contain these phrases
  Wikis     where the Links and Names checks look

The first run takes a baseline and reports nothing; after that only changes
are reported, in the daily issue. Its memory is kept under "deep" in
daily_state.json. It never edits any wiki.
"""
import os
import time
import urllib.parse
from datetime import datetime

import patrol  # shared HTTP helpers, user agent and ROOT

ROOT = patrol.ROOT
SETTINGS = "deep-sweep.txt"
PAUSE = 0.2          # seconds between requests, to stay polite
PAGE_NS = "0|14"     # articles, categories
FILE_NS = "6"        # files
MAX_HITS = 500       # most search results read per query
META = "meta.wikimedia.org"


def root():
    return patrol.ROOT


def read_settings():
    out = {"Accounts": [], "Links": [], "Names": [], "Wikis": []}
    path = os.path.join(root(), SETTINGS)
    if not os.path.exists(path):
        return out
    section = None
    for raw in open(path, encoding="utf-8"):
        line = raw.strip()
        if not line:
            continue
        if line.startswith("## "):
            section = line[3:].strip().title()
            continue
        if line.startswith("#") or section not in out:
            continue
        if section in ("Links", "Wikis"):
            line = line.split("://", 1)[-1].strip("/ ")
        out[section].append(line)
    return out


def call(wiki, **params):
    time.sleep(PAUSE)
    return patrol.api(wiki, **params)


def page_url(wiki, title):
    return f"https://{wiki}/wiki/" + urllib.parse.quote(title.replace(" ", "_"))


def short(wiki):
    return wiki.replace(".wikipedia.org", "").replace("www.", "").replace(".org", "")


def when(ts):
    try:
        return datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ").strftime("%d %b %H:%M UTC")
    except (TypeError, ValueError):
        return ts or "?"


def note_failure(state, key, message, problems):
    """Report a failing check once, not on every run."""
    failing = state.setdefault("_failing", {})
    if key not in failing:
        problems.append(message)
    failing[key] = message


def clear_failure(state, key):
    state.setdefault("_failing", {}).pop(key, None)


# ------------------------------------------------------------ 1. accounts
def global_info(user):
    q = call(META, action="query", meta="globaluserinfo", guiuser=user, guiprop="merged")
    return q.get("query", {}).get("globaluserinfo", {})


def contribs(wiki, user):
    q = call(wiki, action="query", list="usercontribs", ucuser=user, uclimit="50",
             ucprop="ids|title|timestamp|comment|sizediff|flags")
    return q.get("query", {}).get("usercontribs", [])


def block_text(b):
    if not b:
        return None
    exp = b.get("expiry", "?")
    exp = "indefinitely" if exp in ("infinity", "infinite", "indefinite") else f"until {exp}"
    return f"blocked {exp}"


def check_accounts(state, settings, out, problems, first):
    seen = state.setdefault("accounts", {})
    for user in settings["Accounts"]:
        key = f"account|{user}"
        try:
            info = global_info(user)
        except Exception as e:  # noqa: BLE001
            note_failure(state, key, f"Could not look up {user}: {e}", problems)
            continue
        if info.get("missing") or "merged" not in info:
            note_failure(state, key, f"No global account called {user}; check the spelling "
                         f"in {SETTINGS}", problems)
            continue
        clear_failure(state, key)
        prev = seen.get(user)
        acct = {"locked": bool(info.get("locked")), "wikis": {}}
        if prev and acct["locked"] and not prev.get("locked"):
            out.append(f"- **{user}** has been **globally locked**")
        for m in info.get("merged", []):
            wiki = m.get("url", "").split("://", 1)[-1].strip("/")
            if not wiki:
                continue
            old = (prev or {}).get("wikis", {}).get(wiki, {})
            w = {"editcount": m.get("editcount", 0), "block": block_text(m.get("blocked")),
                 "last": old.get("last", 0)}
            if prev and not old:
                out.append(f"- **{user}** now has an account on **{short(wiki)}**")
            if prev and old and w["block"] != old.get("block"):
                out.append(f"- **{user}** on {short(wiki)}: "
                           + (w["block"] if w["block"] else "no longer blocked"))
            if w["editcount"] and (not old or w["editcount"] != old.get("editcount")):
                try:
                    edits = contribs(wiki, user)
                except Exception as e:  # noqa: BLE001
                    note_failure(state, f"contribs|{user}|{wiki}",
                                 f"Could not read {user}'s edits on {short(wiki)}: {e}", problems)
                    w["editcount"] = old.get("editcount", 0)  # try again next run
                    acct["wikis"][wiki] = w
                    continue
                clear_failure(state, f"contribs|{user}|{wiki}")
                new = [c for c in edits if c["revid"] > w["last"]]
                if prev:  # report only after the baseline
                    for c in sorted(new, key=lambda c: c["revid"]):
                        out.append(edit_line(user, wiki, c))
                if edits:
                    w["last"] = max(w["last"], max(c["revid"] for c in edits))
            acct["wikis"][wiki] = w
        seen[user] = acct


def edit_line(user, wiki, c):
    diff = f"https://{wiki}/w/index.php?diff={c['revid']}"
    size = c.get("sizediff")
    size = f"{size:+,} bytes" if isinstance(size, int) else ""
    live = ("**latest version of the page**" if c.get("top")
            else "page edited since, check whether it's still there")
    summary = (c.get("comment") or "").strip()
    summary = f' "{summary}"' if summary else " (no summary)"
    return (f"- **{user}** on {short(wiki)}: [{c['title']}]({page_url(wiki, c['title'])}), "
            f"{when(c.get('timestamp'))}, {size}{summary}. [diff]({diff}), {live}")


# --------------------------------------------------------------- 2. links
def link_titles(wiki, domain):
    titles = set()
    for pattern in (domain, "*." + domain):
        for proto in ("https", "http"):
            cont = {}
            while True:
                q = call(wiki, action="query", list="exturlusage", euquery=pattern,
                         euprotocol=proto, euprop="title", eulimit="500", **cont)
                titles.update(r["title"] for r in q.get("query", {}).get("exturlusage", []))
                if "continue" not in q:
                    break
                cont = {"euoffset": q["continue"].get("euoffset", "")}
                if not cont["euoffset"]:
                    break
    return sorted(titles)


def check_links(state, settings, out, problems, first):
    seen = state.setdefault("links", {})
    for domain in settings["Links"]:
        for wiki in settings["Wikis"]:
            key = f"{wiki}|{domain}"
            try:
                titles = link_titles(wiki, domain)
            except Exception as e:  # noqa: BLE001
                note_failure(state, f"links|{key}",
                             f"Link check for {domain} failed on {short(wiki)}: {e}", problems)
                continue
            clear_failure(state, f"links|{key}")
            if key in seen:
                for t in sorted(set(titles) - set(seen[key])):
                    out.append(f"- [{t}]({page_url(wiki, t)}) on {short(wiki)} now links to "
                               f"**{domain}**")
            seen[key] = titles


# --------------------------------------------------------------- 3. names
def parse_name(line):
    """'Antoine V + Araucan, Patagon' -> ('Antoine V', ['Araucan', 'Patagon']).
    The page must contain the name and at least one word starting with one of the rest."""
    phrase, _, rest = line.partition(" + ")
    return phrase.strip(), [w.strip(" *") for w in rest.split(",") if w.strip(" *")]


def search_all(wiki, query, namespaces):
    titles, cont = set(), {}
    while True:
        q = call(wiki, action="query", list="search", srsearch=query,
                 srnamespace=namespaces, srlimit="100", srprop="", **cont)
        titles.update(r["title"] for r in q.get("query", {}).get("search", []))
        offset = q.get("continue", {}).get("sroffset")
        if not offset or offset >= MAX_HITS:
            return titles
        cont = {"sroffset": str(offset)}


def search_titles(wiki, phrase, words=()):
    # Vikidia has a basic search: no insource:, and "Araucan*" misses "d'Araucanie".
    # It's small, so the plain name is enough there.
    if wiki.endswith("vikidia.org"):
        return sorted(search_all(wiki, f'"{phrase}"', PAGE_NS + "|" + FILE_NS))
    titles = set()
    for extra in [f" {w}*" for w in words] or [""]:
        titles |= search_all(wiki, f'"{phrase}"{extra}', PAGE_NS)
        # insource: reads a file's description page, not the text inside scanned books
        titles |= search_all(wiki, f'insource:"{phrase}"{extra}', FILE_NS)
    return sorted(titles)


def check_names(state, settings, out, problems, first):
    seen = state.setdefault("names", {})
    # forget names and wikis no longer listed; a changed line takes a fresh baseline
    wanted = {f"{wiki}|{line}" for line in settings["Names"] for wiki in settings["Wikis"]}
    for key in set(seen) - wanted:
        del seen[key]
    for line in settings["Names"]:
        phrase, words = parse_name(line)
        for wiki in settings["Wikis"]:
            key = f"{wiki}|{line}"
            try:
                titles = search_titles(wiki, phrase, words)
            except Exception as e:  # noqa: BLE001
                note_failure(state, f"names|{key}",
                             f'Search for "{phrase}" failed on {short(wiki)}: {e}', problems)
                continue
            clear_failure(state, f"names|{key}")
            if key in seen:
                for t in sorted(set(titles) - set(seen[key])):
                    out.append(f'- "{phrase}" now appears on [{t}]({page_url(wiki, t)}) '
                               f"({short(wiki)})")
            seen[key] = titles


# ---------------------------------------------------------------- run
SECTIONS = ("Tracked accounts", "New links to watched sites", "Watched names on other wikis")


def run(state):
    """Run the deep sweep. state is the dict kept under "deep" in daily_state.json.
    Returns (sections, problems, first)."""
    settings = read_settings()
    first = not state.get("_baselined")
    sections = {h: [] for h in SECTIONS}
    problems = []
    check_accounts(state, settings, sections[SECTIONS[0]], problems, first)
    check_links(state, settings, sections[SECTIONS[1]], problems, first)
    check_names(state, settings, sections[SECTIONS[2]], problems, first)
    state["_baselined"] = True
    return sections, problems, first
