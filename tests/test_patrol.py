"""Offline test: replays the 15 Dec Sophia (Gnosticism) vandalism through the bot."""
import json, os, shutil, sys, tempfile
HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, ".."))
import patrol  # noqa: E402

REVS = json.load(open(os.path.join(HERE, "fixtures", "sophia_revisions.json")))
DIFF = open(os.path.join(HERE, "fixtures", "sophia_diff_1391705663.html")).read()


def fake_api(wiki, **p):
    if p.get("prop") == "info":
        return {"query": {"pages": [{"title": "Sophia (Gnosticism)", "lastrevid": 1391712316}]}}
    if p.get("prop") == "revisions":
        end = int(p["rvendid"])
        return {"query": {"pages": [{"revisions": [r for r in REVS if r["revid"] >= end]}]}}
    if p.get("action") == "compare":
        return {"compare": {"body": DIFF if p["torev"] == "1391705663" else ""}}
    if p.get("list") == "users":
        return {"query": {"users": [{"name": "Ancient Greek Scribe", "editcount": 9000},
                                    {"name": "T430", "editcount": 50000}]}}
    raise AssertionError(p)


def test_sophia_replay():
    tmp = tempfile.mkdtemp()
    for f in ("patrol.py", "watchwords.txt"):
        shutil.copy(os.path.join(HERE, "..", f), tmp)
    json.dump({"pages": [{"tab": "Gnostic", "wiki": "en.wikipedia.org",
                          "title": "Sophia (Gnosticism)"}]}, open(os.path.join(tmp, "pages.json"), "w"))
    json.dump({"en.wikipedia.org|Sophia (Gnosticism)": 1390674549},
              open(os.path.join(tmp, "state.json"), "w"))
    patrol.ROOT = tmp
    patrol.api = fake_api
    patrol.revert_risk = lambda w, r: None
    patrol.main()
    report = open(os.path.join(tmp, "report.md")).read()
    print(report)
    assert "3 edit(s) to check" in report
    assert "watchword: Carmala, Connie, Morgan -Lee" in report
    assert "already reverted" in report
    assert "STILL LIVE" not in report
    assert "2 routine edit(s)" in report
    state = json.load(open(os.path.join(tmp, "state.json")))
    assert state["en.wikipedia.org|Sophia (Gnosticism)"] == 1391712316


if __name__ == "__main__":
    test_sophia_replay()
    print("OK")
