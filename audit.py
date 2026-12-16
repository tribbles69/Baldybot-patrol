#!/usr/bin/env python3
"""BaldyBot one-off audit (read-only).

For every page in pages.json it reads the current wikitext and the links on
the page, then records:
  - size, number of references, references per 1,000 characters
  - citation-needed and similar inline tags, dead-link tags
  - maintenance banners (more citations needed, unreferenced, original research...)
  - sections with real prose but no citation at all
  - red links (links to articles that don't exist), ranked across all pages

Writes audit.json (full data) and audit.md (a readable summary).
"""
import json
import os
import re
import sys
import time
from collections import Counter, defaultdict

import patrol

ROOT = patrol.ROOT
INLINE = {
    "citation needed": "cn", "cn": "cn", "fact": "cn", "citation needed span": "cn",
    "better source needed": "better source", "better source": "better source",
    "unreliable source?": "unreliable source", "self-published inline": "self-published",
    "failed verification": "failed verification", "verification needed": "verify",
    "when": "when", "who": "who", "which": "which", "by whom": "who",
    "clarify": "clarify", "dubious": "dubious", "page needed": "page needed",
    "full citation needed": "full citation", "original research inline": "OR",
}
DEAD = {"dead link", "deadlink", "dl", "link rot", "404"}
BANNERS = {
    "more citations needed": "More citations needed", "refimprove": "More citations needed",
    "more citations needed section": "More citations needed (section)",
    "refimprove section": "More citations needed (section)",
    "unreferenced": "Unreferenced", "unreferenced section": "Unreferenced section",
    "more footnotes": "More footnotes", "more footnotes needed": "More footnotes",
    "no footnotes": "No footnotes", "original research": "Original research",
    "primary sources": "Primary sources", "religious text primary": "Religious text primary",
    "one source": "One source", "expert needed": "Expert needed", "notability": "Notability",
    "peacock": "Peacock", "tone": "Tone", "essay-like": "Essay-like", "cleanup": "Cleanup",
    "disputed": "Disputed", "pov": "POV", "npov": "POV", "lead too short": "Lead too short",
    "self-published": "Self-published sources", "third-party": "Third-party sources",
    "update": "Needs update", "outdated": "Needs update", "orphan": "Orphan",
    "stub": "Stub", "copy edit": "Copy edit", "confusing": "Confusing",
    "overly detailed": "Overly detailed", "fringe theories": "Fringe theories",
    "coi": "Conflict of interest", "autobiography": "Autobiography", "advert": "Advert",
    "close paraphrasing": "Close paraphrasing", "citation style": "Citation style",
    "unbalanced": "Unbalanced", "very long": "Very long", "multiple issues": None,
}
SKIP_SECTIONS = re.compile(r"see also|references|notes|footnotes|further reading|external links|"
                           r"bibliography|sources|citations|works cited|gallery|literature|"
                           r"editions|translations|primary sources|secondary sources", re.I)
TPL_NAME = re.compile(r"\{\{\s*([^{}|\n]+?)\s*[|}]")


def strip_templates(text):
    prev = None
    while prev != text:
        prev = text
        text = re.sub(r"\{\{[^{}]*\}\}", "", text)
    return text


def prose_len(text):
    t = strip_templates(text)
    t = re.sub(r"<ref[^>]*/>|<ref[^>]*>.*?</ref>", "", t, flags=re.S)
    t = re.sub(r"\[\[(?:File|Image|Category):[^\]]*\]\]", "", t, flags=re.I)
    t = re.sub(r"\{\|.*?\|\}", "", t, flags=re.S)
    t = re.sub(r"<!--.*?-->", "", t, flags=re.S)
    t = re.sub(r"^\s*[*#:;|!].*$", "", t, flags=re.M)  # lists, tables
    return len(re.sub(r"\s+", " ", t).strip())


def cited(text):
    return bool(re.search(r"<ref|\{\{\s*(sfn|sfnp|harvnb|harv|rp|efn)\b", text, re.I))


def analyse(text):
    names = Counter(m.group(1).strip().lower().replace("_", " ")
                    for m in TPL_NAME.finditer(text))
    inline = Counter()
    for n, c in names.items():
        if n in INLINE:
            inline[INLINE[n]] += c
    banners = sorted({BANNERS[n] for n in names if n in BANNERS and BANNERS[n]}
                     | {"Stub" for n in names if n.endswith("-stub")})
    refs = len(re.findall(r"<ref(?:\s[^>/]*)?>", text, re.I)) \
        + len(re.findall(r"\{\{\s*(?:sfn|sfnp|harvnb)\b", text, re.I))
    dead = sum(c for n, c in names.items() if n in DEAD)
    parts = re.split(r"^==\s*([^=].*?)\s*==\s*$", text, flags=re.M)
    unsourced = []  # the lead is skipped: it may summarise a cited body (MOS:LEADCITE)
    for i in range(1, len(parts) - 1, 2):
        head, body = parts[i].strip(), parts[i + 1]
        if SKIP_SECTIONS.search(head):
            continue
        if prose_len(body) > 400 and not cited(body):
            unsourced.append(head)
    dab = any(n in ("dab", "disambiguation", "disambig", "set index article", "sia")
              or n.endswith(" disambiguation") for n in names)
    return {"length": len(text), "refs": refs, "disambiguation": dab, "inline": dict(inline), "dead": dead,
            "banners": banners, "unsourced_sections": unsourced,
            "refs_per_k": round(refs / max(1, prose_len(text)) * 1000, 2),
            "no_refs_at_all": refs == 0 and not cited(text)}


def wikitext_batch(wiki, titles):
    q = patrol.api(wiki, action="query", prop="revisions", rvprop="content", rvslots="main",
                   titles="|".join(titles), redirects="1").get("query", {})
    alias = {n["from"]: n["to"] for n in q.get("normalized", []) + q.get("redirects", [])}
    found = {}
    for p in q.get("pages", []):
        revs = p.get("revisions")
        if revs:
            found[p["title"]] = revs[0]["slots"]["main"]["content"]
    out = {}
    for t in titles:
        c = t
        for _ in range(3):
            c = alias.get(c, c)
        out[t] = (c, found.get(c))
    return out


def red_links(wiki, title):
    reds, cont = [], {}
    while True:
        q = patrol.api(wiki, action="query", generator="links", titles=title, gplnamespace="0",
                       gpllimit="max", prop="info", **cont)
        for p in q.get("query", {}).get("pages", []):
            if p.get("missing"):
                reds.append(p["title"])
        if "continue" not in q:
            return reds
        cont = {k: v for k, v in q["continue"].items() if k != "continue"}


def main():
    pages = patrol.load_json("pages.json", {"pages": []})["pages"]
    by_wiki = defaultdict(list)
    for p in pages:
        by_wiki[p["wiki"]].append(p)
    results, problems = [], []
    for wiki, plist in by_wiki.items():
        titles = [p["title"] for p in plist]
        for i in range(0, len(titles), 25):
            try:
                texts = wikitext_batch(wiki, titles[i:i + 25])
            except Exception as e:  # noqa: BLE001
                problems.append(f"{wiki}: could not fetch batch: {e}")
                continue
            for p in plist[i:i + 25]:
                canon, text = texts[p["title"]]
                if text is None:
                    problems.append(f"Missing: {p['title']} ({wiki})")
                    continue
                r = {"tab": p["tab"], "wiki": wiki, "title": canon}
                r.update(analyse(text))
                try:
                    r["red_links"] = red_links(wiki, canon)
                except Exception as e:  # noqa: BLE001
                    r["red_links"] = []
                    problems.append(f"Red links failed for {canon}: {e}")
                results.append(r)
                time.sleep(0.2)

    for r in results:
        if r.get("disambiguation"):
            r["score"] = 0
            continue
        cn = sum(r["inline"].values())
        r["score"] = (cn + 3 * len(r["unsourced_sections"]) + 4 * len(
            [b for b in r["banners"] if b != "Stub"]) + r["dead"]
            + (5 if r["no_refs_at_all"] else 0)
            + (3 if r["refs_per_k"] < 0.5 and r["length"] > 3000 else 0))
    results.sort(key=lambda r: -r["score"])
    reds = Counter()
    where = defaultdict(set)
    for r in results:
        for t in r["red_links"]:
            reds[t] += 1
            where[t].add(r["title"])
    red_rank = [{"title": t, "count": c, "linked_from": sorted(where[t])}
                for t, c in reds.most_common()]
    with open(os.path.join(ROOT, "audit.json"), "w", encoding="utf-8") as f:
        json.dump({"pages": results, "red_links": red_rank, "problems": problems},
                  f, ensure_ascii=False, indent=1)
    lines = [f"# Audit: {len(results)} pages\n", "## Worst first\n",
             "| Page | Tab | Score | Refs | cn | Unsourced sections | Banners |",
             "|---|---|---|---|---|---|---|"]
    for r in results[:60]:
        lines.append(f"| {r['title']} | {r['tab']} | {r['score']} | {r['refs']} | "
                     f"{sum(r['inline'].values())} | {len(r['unsourced_sections'])} | "
                     f"{', '.join(r['banners'])} |")
    lines += ["", "## Most-wanted red links\n"]
    lines += [f"- {x['title']} ({x['count']})" for x in red_rank[:50]]
    if problems:
        lines += ["", "## Problems\n"] + [f"- {p}" for p in problems]
    with open(os.path.join(ROOT, "audit.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    print(f"audited={len(results)} red_links={len(red_rank)} problems={len(problems)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
