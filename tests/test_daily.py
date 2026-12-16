"""Offline test of the daily checks with a fake Wikipedia."""
import json, os, sys, tempfile
HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, ".."))
import patrol  # noqa: E402
import daily   # noqa: E402

DAY = {"n": 1}


def fake_api(wiki, **p):
    d = DAY["n"]
    if p.get("list") == "categorymembers":
        m = ["Barbelo"] + (["Syzygy (Gnosticism)"] if d == 2 else [])
        return {"query": {"categorymembers": [{"title": t} for t in m]}}
    if p.get("list") == "usercontribs":
        return {"query": {"usercontribs": [{"pageid": 1, "title": "Syntagma of Hippolytus"}]}}
    if p.get("prop") == "categories|info":
        cats = [{"title": "Category:Lost Christian texts"}]
        if d == 2:
            cats.append({"title": "Category:Articles for deletion"})
        return {"query": {"pages": [{"pageid": 1, "ns": 0, "title": "Syntagma of Hippolytus",
                                     "categories": cats}]}}
    if p.get("action") == "pagetriagelist":
        return {"pagetriagelist": {"pages": [{"patrol_status": "1" if d == 2 else "0",
                                              "reviewer": "Mccapra" if d == 2 else "",
                                              "afd_status": "1" if d == 2 else "0"}]}}
    if p.get("list") == "search":
        hits = ["Kingdom of Araucanía and Patagonia"] + (["Mapuche"] if d == 2 else [])
        return {"query": {"search": [{"title": t} for t in hits]}}
    raise AssertionError(p)


def test_daily():
    tmp = tempfile.mkdtemp()
    json.dump({"pages": [{"tab": "Gnostic", "wiki": "en.wikipedia.org", "title": "Barbelo"}]},
              open(os.path.join(tmp, "pages.json"), "w"))
    json.dump({"categories": {"en.wikipedia.org": ["Category:Gnostic cosmology"]},
               "my_username": "BaldyBassist",
               "sweep": {"en.wikipedia.org": ["Lafayne"]}}, open(os.path.join(tmp, "daily.json"), "w"))
    daily.ROOT = patrol.ROOT = tmp
    patrol.api = fake_api
    daily.main()
    assert not os.path.exists(os.path.join(tmp, "daily_report.md"))
    DAY["n"] = 2
    daily.main()
    r = open(os.path.join(tmp, "daily_report.md")).read()
    print(r)
    assert "Syzygy (Gnosticism)" in r and "now on the hourly watch" in r
    assert "reviewed by Mccapra" in r and "nominated for deletion" in r
    assert "Articles for deletion" in r
    assert '"Lafayne" now appears on [Mapuche]' in r
    pages = json.load(open(os.path.join(tmp, "pages.json")))["pages"]
    assert any(p["title"] == "Syzygy (Gnosticism)" for p in pages)


if __name__ == "__main__":
    test_daily()
    print("OK")
