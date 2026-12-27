"""Offline test: 'Title + words' pages, and deleted pages that come back."""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import patrol  # noqa: E402

DRP, FR = "Wikipédia:Demande de restauration de page", "fr.wikipedia.org"
KEY = f"{FR}|{DRP}"
TEXT = {2: "[[Tom Dingler]]", 3: "== [[Antoine V]] ==", 4: "Bonjour, refusé.", 5: "[[Stych]]"}
NOTE = {4: "/* Antoine V */ Réponse"}
now = {"rev": 1, "article": None, "down": False}


def fake(wiki, **p):
    if p.get("prop") == "info":
        ids = {DRP: now["rev"], "Antoine V": now["article"]}
        return {"query": {"pages": [{"title": t, "lastrevid": ids[t]} if ids[t]
                                    else {"title": t, "missing": True}
                                    for t in p["titles"].split("|")]}}
    if p.get("prop") == "revisions" and p["titles"] == "Antoine V":
        return {"query": {"pages": [{"revisions": [{"revid": 90, "parentid": 0, "user": "X",
                "timestamp": "2026-12-28T10:00:00Z", "size": 500}]}]}}
    if p.get("prop") == "revisions":
        return {"query": {"pages": [{"revisions": [
            {"revid": i, "parentid": i - 1, "user": "Someone", "size": 1000 + i, "tags": [],
             "timestamp": f"2026-12-28T0{i}:00:00Z", "comment": NOTE.get(i, "")}
            for i in range(1, now["rev"] + 1)]}]}}
    if p.get("action") == "compare":
        if now["down"]:
            raise OSError("no wifi")
        return {"compare": {"body": f'class="diff-addedline"><div>{TEXT[int(p["torev"])]}</div></td>'}}
    return {"query": {"users": []}}


patrol.api, patrol.revert_risk = fake, lambda w, r: None
pages = [p for p in patrol.load_pages() if p["wiki"] == FR and p["title"] in (DRP, "Antoine V")]
assert len(pages) == 2 and "Antoine V" in next(p for p in pages if p["title"] == DRP)["only"]
state = {}
assert patrol.check(pages, state, [])[0] == []          # baseline
now["rev"] = 2
assert patrol.check(pages, state, [])[:2] == ([], [])   # someone else's request: silence
now["rev"], now["down"] = 5, True
flagged, _, problems = patrol.check(pages, state, [])
assert not flagged and problems and state[KEY] == 2     # unreadable: not skipped for good
now["down"] = False
flagged, routine, _ = patrol.check(pages, state, [])
assert [e["revid"] for e in flagged] == [3, 4] and not routine   # request, and the reply to it
assert patrol.check(pages, state, [])[0] == []          # never twice
now["article"] = 90
flagged = patrol.check(pages, state, [])[0]
assert len(flagged) == 1 and "missing and now exists" in flagged[0]["reasons"][0]
assert patrol.check(pages, state, [])[0] == []
patrol.build_report(flagged, [], [], False, 2)
print("OK")
