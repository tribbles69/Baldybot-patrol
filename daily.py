#!/usr/bin/env python3
"""BaldyBot daily checks (read-only). Runs once a day.

1. New pages: articles newly added to the watched categories. New ones are
   added to pages.txt so the hourly patrol starts watching them.
2. Your articles: every page BaldyBassist created (articles and drafts).
   Reports new-page review status and any category added or removed since
   yesterday, which is how deletion, cleanup and AfC tags show up.
3. Wikipedia-wide sweep: searches for each phrase in sweep.txt and reports
   pages that newly contain it, including pages not in the tracker.
4. Deep sweep (sweep.py, settings in deep-sweep.txt): every edit by the tracked
   accounts on any Wikimedia wiki, new links to watched sites and watched names
   on the listed wikis.
5. UK registers (registers.py, names in registers.txt): new companies and
   charities using a watched name.

Categories come from categories.txt. Writes daily_state.json and, when there is anything to say, daily_report.md.
"""
import json
import os
import sys
import urllib.parse
from datetime import datetime, timezone

import patrol  # shared HTTP helpers, user agent and ROOT
import registers  # UK company and charity registers
import sweep   # deep sweep: tracked accounts, links and names on many wikis

ROOT = patrol.ROOT


def load(name, default):
    p = os.path.join(ROOT, name)
    if os.path.exists(p):
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    return default


def save(name, data, indent=1):
    with open(os.path.join(ROOT, name), "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=indent, sort_keys=True)


def url(wiki, title):
    return f"https://{wiki}/wiki/" + urllib.parse.quote(title.replace(" ", "_"))


# ------------------------------------------------------------ 1. new pages
def category_members(wiki, cat):
    titles, cont = [], {}
    while True:
        q = patrol.api(wiki, action="query", list="categorymembers", cmtitle=cat,
                       cmnamespace="0", cmlimit="500", **cont)
        titles += [m["title"] for m in q.get("query", {}).get("categorymembers", [])]
        if "continue" not in q:
            return titles
        cont = {"cmcontinue": q["continue"]["cmcontinue"]}


def check_categories(state, pages, out, problems):
    watched = {(p["wiki"], p["title"]) for p in pages}
    seen = state.setdefault("categories", {})
    added_pages = []
    for c in patrol.read_list("categories.txt"):
        wiki, cat = c["wiki"], c["text"]
        if not cat.startswith("Category:"):
            cat = "Category:" + cat
        key = f"{wiki}|{cat}"
        try:
            members = category_members(wiki, cat)
        except Exception as e:  # noqa: BLE001
            problems.append(f"Could not read {cat}: {e}")
            continue
        if not members and key not in seen:
            problems.append(f"{cat} is empty or doesn't exist; remove it from categories.txt")
        old = set(seen.get(key, []))
        if key in seen:
            for t in sorted(set(members) - old):
                added = (wiki, t) not in watched
                if added:
                    added_pages.append({"tab": "Gnostic" if "nost" in cat or "Nag" in cat
                                        else "Royalty" if "elf" in cat or "proclaimed" in cat
                                        else "Local", "wiki": wiki, "title": t})
                    watched.add((wiki, t))
                out.append(f"- [{t}]({url(wiki, t)}) joined {cat}"
                           + (" — now on the hourly watch" if added else ""))
        seen[key] = sorted(members)
    if added_pages:
        patrol.add_pages(added_pages)


# ------------------------------------------------------- 2. your articles
STATUS = {"0": "not yet reviewed", "1": "reviewed", "2": "patrolled", "3": "autopatrolled"}


MY_USERNAME = "BaldyBassist"


def check_own(state, out, problems):
    wiki, me = "en.wikipedia.org", MY_USERNAME
    try:
        q = patrol.api(wiki, action="query", list="usercontribs", ucuser=me, ucshow="new",
                       ucnamespace="0|118", uclimit="500", ucprop="title|ids")
    except Exception as e:  # noqa: BLE001
        problems.append(f"Could not list your articles: {e}")
        return
    created = {c["pageid"]: c["title"] for c in q.get("query", {}).get("usercontribs", [])}
    seen = state.setdefault("own", {})
    ids = list(created)
    for i in range(0, len(ids), 50):
        chunk = "|".join(str(x) for x in ids[i:i + 50])
        try:
            info = patrol.api(wiki, action="query", pageids=chunk, prop="categories|info",
                              clprop="hidden", cllimit="max").get("query", {})
        except Exception as e:  # noqa: BLE001
            problems.append(f"Could not read your articles: {e}")
            continue
        for p in info.get("pages", []):
            if p.get("missing"):
                if seen.get(str(p["pageid"]), {}).get("title"):
                    out.append(f"- **{created.get(p['pageid'])}** no longer exists (deleted or moved)")
                continue
            pid, title = str(p["pageid"]), p["title"]
            cats = sorted(c["title"].replace("Category:", "") for c in p.get("categories", []))
            review = None
            if p["ns"] == 0:
                try:
                    t = patrol.api(wiki, action="pagetriagelist", page_id=pid,
                                   format="json")["pagetriagelist"]["pages"]
                    if t:
                        r = t[0]
                        review = STATUS.get(str(r.get("patrol_status")), "?")
                        if r.get("reviewer"):
                            review += f" by {r['reviewer']}"
                        for k, label in (("afd_status", "nominated for deletion (AfD)"),
                                         ("prod_status", "proposed for deletion (PROD)"),
                                         ("csd_status", "tagged for speedy deletion"),
                                         ("blp_prod_status", "BLP PROD")):
                            if str(r.get(k, "0")) != "0":
                                review += f"; **{label}**"
                except Exception:  # noqa: BLE001
                    review = None
            prev = seen.get(pid)
            link = f"[{title}]({url(wiki, title)})"
            if prev is None:
                if state.get("_baselined"):
                    out.append(f"- New article of yours: {link}" + (f" ({review})" if review else ""))
            else:
                if prev.get("title") != title:
                    out.append(f"- {prev['title']} was moved to {link}")
                if review and prev.get("review") != review:
                    out.append(f"- {link}: {review}")
                gained = sorted(set(cats) - set(prev.get("cats", [])))
                lost = sorted(set(prev.get("cats", [])) - set(cats))
                if gained:
                    out.append(f"- {link} gained categories: " + "; ".join(gained))
                if lost:
                    out.append(f"- {link} lost categories: " + "; ".join(lost))
            seen[pid] = {"title": title, "cats": cats, "review": review}


# ----------------------------------------------------- 3. Wikipedia sweep
def search_titles(wiki, phrase):
    q = patrol.api(wiki, action="query", list="search", srsearch=f'"{phrase}"',
                   srnamespace="0", srlimit="100", srprop="")
    return sorted(r["title"] for r in q.get("query", {}).get("search", []))


def check_sweep(state, out, problems):
    seen = state.setdefault("sweep", {})
    for item in patrol.read_list("sweep.txt"):
        wiki, ph = item["wiki"], item["text"]
        key = f"{wiki}|{ph}"
        try:
            hits = search_titles(wiki, ph)
        except Exception as e:  # noqa: BLE001
            problems.append(f"Search failed for \"{ph}\" on {wiki}: {e}")
            continue
        if key in seen:
            for t in sorted(set(hits) - set(seen[key])):
                out.append(f"- \"{ph}\" now appears on [{t}]({url(wiki, t)}) "
                           f"({wiki.split('.')[0]})")
        seen[key] = hits


def main():
    state = load("daily_state.json", {})
    pages = patrol.load_pages()
    first = not state.get("_baselined")
    sections = {"New pages in watched categories": [], "Your articles": [],
                "Watch phrases found elsewhere on Wikipedia": []}
    problems = []
    check_categories(state, pages, sections["New pages in watched categories"], problems)
    check_own(state, sections["Your articles"], problems)
    check_sweep(state, sections["Watch phrases found elsewhere on Wikipedia"], problems)
    deep, deep_problems, deep_first = sweep.run(state.setdefault("deep", {}))
    sections.update(deep)
    problems += deep_problems
    uk, uk_problems = registers.run(state.setdefault("registers", {}))
    sections[registers.HEAD] = uk
    problems += uk_problems
    state["_baselined"] = True
    save("daily_state.json", state)

    lines = []
    if first:
        lines.append("First daily run: baseline taken. Changes are reported from tomorrow.\n")
    elif deep_first:
        lines.append("Deep sweep added: baseline taken today. Its changes are reported from tomorrow.\n")
    for head, items in sections.items():
        if items:
            lines += [f"## {head}\n"] + items + [""]
    if problems:
        lines += ["## Bot problems\n"] + [f"- {p}" for p in problems] + [""]
    has_news = any(sections.values()) or problems or (deep_first and not first)
    report = os.path.join(ROOT, "daily_report.md")
    if has_news:
        lines.append("_Read-only bot. It never edits Wikipedia._")
        with open(report, "w", encoding="utf-8") as f:
            f.write("\n".join(lines))
    elif os.path.exists(report):
        os.remove(report)
    sweep_hits = bool(sections["Watch phrases found elsewhere on Wikipedia"]) or \
        any(deep.values()) or bool(uk)
    print(f"news={bool(has_news)} sweep_hits={sweep_hits} first={first}")
    gh_out = os.environ.get("GITHUB_OUTPUT")
    if gh_out:
        with open(gh_out, "a") as f:
            f.write(f"title=Daily wiki check, {datetime.now(timezone.utc):%d %b %Y}\n")
            f.write(f"sweep_hits={'true' if sweep_hits else 'false'}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
