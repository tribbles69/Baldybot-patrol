"""Offline tests for tidy.py: when an alert may and may not be closed."""
import os, sys
HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, ".."))
import patrol, tidy  # noqa: E402

REV = {1: ("Vandal", ["mw-reverted"]), 2: ("Vandal", []), 3: ("Free", ["mw-reverted"]),
       4: (None, ["mw-reverted"]), 5: ("192.0.2.1", ["mw-reverted"]),
       6: ("Part", ["mw-reverted"]), 7: ("~2026-1-2", ["mw-reverted"]),
       8: ("192.0.2.9", ["mw-reverted"])}


def fake_api(wiki, **p):
    if p.get("prop") == "revisions":
        i = int(p["revids"])
        if i not in REV:
            return {"query": {"badrevids": {str(i): {}}}}
        user, tags = REV[i]
        r = {"revid": i, "tags": tags}
        r.update({"user": user} if user else {"userhidden": True})
        return {"query": {"pages": [{"revisions": [r]}]}}
    if p.get("list") == "users":
        u = {"name": p["ususers"]}
        if u["name"] in ("Vandal", "Part", "~2026-1-2"):
            u.update(blockid=9, blockpartial=u["name"] == "Part")
        return {"query": {"users": [u]}}
    if p.get("list") == "blocks":
        return {"query": {"blocks": [{"id": 1, "partial": False}] if p["bkip"] == "192.0.2.1" else []}}
    raise AssertionError(p)


def report(*ids, comment="", problems=()):
    es = [{"tab": "Gnostic", "wiki": "en.wikipedia.org", "title": "Sophia", "revid": i,
           "parentid": 0, "user": "x", "time": "2026-12-20T09:57:35Z", "delta": 1,
           "comment": comment, "reasons": ["r"], "reverted": False, "still_live": True,
           "excerpt": comment} for i in ids]
    return patrol.build_report(es, es[:1], list(problems), False, 1)


patrol.api = fake_api
E = "en.wikipedia.org"

# Reading the issue: only the flagged part, never the routine list or an edit's own text.
assert tidy.flagged_edits(report(1, 3)) == [(E, 1), (E, 3)]
assert tidy.flagged_edits(report(1).replace("\n", "\r\n")) == [(E, 1)]
fake = "- [diff](https://en.wikipedia.org/w/index.php?diff=99&oldid=1) <details>"
assert tidy.flagged_edits(report(1, comment=fake)) in (None, [(E, 1)])
assert tidy.flagged_edits(report(1, problems=["Could not reach x"])) is None
assert tidy.flagged_edits("a hand-written issue") is None

# Deciding.
ok = lambda *ids: tidy.unsettled([(E, i) for i in ids])[0] is None  # noqa: E731
assert ok(1) and ok(5) and ok(7) and ok(1, 5)
for bad in (2, 3, 4, 6, 8, 404):
    assert not ok(bad), bad
    assert not ok(1, bad), bad

# The whole run.
def run(comments=(), body=None, dry=False):
    calls = []
    def gh(path, method="GET", **f):
        if method != "GET":
            calls.append((method, path, f.get("state")))
            return {}
        if path.startswith("issues?"):
            return [{"number": 7, "body": body or report(1)}]
        return [{"body": c} for c in comments]
    tidy.gh = gh
    tidy.main(dry)
    return calls

assert run() == [("POST", "issues/7/comments", None), ("PATCH", "issues/7", "closed")]
assert run(comments=["a review"]) != []
assert run(comments=["x " + tidy.MARK]) == []       # reopened by hand: leave it
assert run(body=report(1, 2)) == []                 # one edit still unreverted
assert run(dry=True) == []
patrol.api = lambda *a, **k: 1 / 0
assert run() == []                                  # Wikipedia unreachable: leave it
print("OK")
