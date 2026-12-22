"""Offline test of the deep sweep with a fake set of wikis."""
import os, sys, tempfile
HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, ".."))
import patrol  # noqa: E402
import sweep   # noqa: E402
import daily   # noqa: E402

RUN = {"n": 1}


def fake_api(wiki, **p):
    n = RUN["n"]
    if p.get("meta") == "globaluserinfo":
        if p["guiuser"] == "Nobody":
            return {"query": {"globaluserinfo": {"missing": True}}}
        merged = [{"url": "https://es.wikipedia.org", "editcount": 12,
                   "blocked": {"expiry": "infinity"}},
                  {"url": "https://fr.wikipedia.org", "editcount": 4 if n == 1 else 6}]
        if n >= 2:
            merged.append({"url": "https://pl.wikipedia.org", "editcount": 0})
        return {"query": {"globaluserinfo": {"name": p["guiuser"], "merged": merged,
                                             "locked": n >= 2}}}
    if p.get("list") == "usercontribs":
        assert wiki in ("es.wikipedia.org", "fr.wikipedia.org"), wiki
        old = [{"revid": 100, "title": "Antoine de Tounens", "timestamp": "2026-11-01T10:00:00Z",
                "comment": "old", "sizediff": 10}]
        if wiki == "fr.wikipedia.org" and n >= 2:
            old = [{"revid": 242493318, "title": "Antoine de Tounens",
                    "timestamp": "2026-12-20T01:43:00Z", "comment": "mise à jour succession",
                    "sizediff": 1781},
                   {"revid": 242492988, "title": "Antoine de Tounens",
                    "timestamp": "2026-12-20T01:37:00Z", "comment": "lien", "sizediff": 1511,
                    "top": True}] + old
        return {"query": {"usercontribs": old}}
    if p.get("list") == "exturlusage":
        hits = []
        if n >= 2 and wiki == "fr.wikipedia.org" and p["euprotocol"] == "https" \
                and p["euquery"] == "araucanie-patagonie.org":
            hits = [{"title": "Antoine de Tounens"}]
        return {"query": {"exturlusage": hits}}
    if p.get("list") == "search":
        if wiki == "pl.wikipedia.org":
            raise OSError("timed out")
        hits = ["Royaume d'Araucanie et de Patagonie"] + (["Mapuche"] if n >= 2 else [])
        return {"query": {"search": [{"title": t} for t in hits]}}
    raise AssertionError(p)


def report(tmp):
    p = os.path.join(tmp, "daily_report.md")
    return open(p).read() if os.path.exists(p) else ""


def test_sweep():
    tmp = tempfile.mkdtemp()
    open(os.path.join(tmp, "deep-sweep.txt"), "w").write(
        "# notes\n## Accounts\nLLA78\nNobody\n\n## Links\nhttps://araucanie-patagonie.org/\n\n"
        "## Names\nLafayne\n\n## Wikis\nfr.wikipedia.org\npl.wikipedia.org\n")
    daily.ROOT = patrol.ROOT = tmp
    sweep.PAUSE = 0
    patrol.api = fake_api
    # the other daily checks have nothing to do (no categories.txt / sweep.txt)
    daily.check_own = lambda state, out, problems: None
    daily.main()
    r = report(tmp)
    print(r)
    assert "No global account called Nobody" in r and "timed out" in r
    RUN["n"] = 2
    daily.main()
    r = report(tmp)
    print(r)
    assert "Deep sweep added" not in r
    assert "globally locked" in r
    assert "now has an account on **pl**" in r
    assert r.index("242492988") < r.index("242493318")   # oldest edit first
    assert "latest version of the page" in r and '"mise à jour succession"' in r
    assert "+1,781 bytes" in r
    assert "now links to **araucanie-patagonie.org**" in r
    assert '"Lafayne" now appears on [Mapuche]' in r
    assert "Nobody" not in r and "timed out" not in r   # failures reported once only
    assert "diff=100)" not in r                          # old edits never reported
    RUN["n"] = 3  # nothing new since run 2
    daily.main()
    assert report(tmp) == ""


def test_added_later():
    """Existing daily state, deep sweep switched on afterwards: one heads-up, no flood."""
    tmp = tempfile.mkdtemp()
    open(os.path.join(tmp, "deep-sweep.txt"), "w").write(
        "## Accounts\nLLA78\n## Wikis\nfr.wikipedia.org\n")
    open(os.path.join(tmp, "daily_state.json"), "w").write('{"_baselined": true}')
    daily.ROOT = patrol.ROOT = tmp
    RUN["n"] = 2
    daily.main()
    r = report(tmp)
    assert "Deep sweep added" in r and "242493318" not in r, r


def test_narrowed_name():
    """Extra words, no text from inside files, more than one page of results, clean switch."""
    assert sweep.parse_name("Lafayne") == ("Lafayne", [])
    assert sweep.parse_name("Antoine V + Araucan, Patagon*") == ("Antoine V", ["Araucan", "Patagon"])
    asked, extra = [], []

    def api(wiki, **p):
        asked.append((wiki, p["srsearch"], p["srnamespace"]))
        if p["srsearch"] == '"Antoine V" Araucan*':
            if "sroffset" not in p:
                return {"query": {"search": [{"title": "A"}]}, "continue": {"sroffset": 100}}
            return {"query": {"search": [{"title": t} for t in ["B"] + extra]}}
        return {"query": {"search": []}}

    patrol.api, sweep.PAUSE = api, 0
    line = "Antoine V + Araucan, Patagon"
    settings = {"Names": [line], "Wikis": ["fr.wikipedia.org", "fr.vikidia.org"]}
    state = {"names": {"fr.wikipedia.org|Antoine V": ["Old scanned book"]}}
    out, problems = [], []
    sweep.check_names(state, settings, out, problems, False)
    assert out == [] and problems == []                  # fresh baseline, no flood
    assert state["names"] == {f"fr.wikipedia.org|{line}": ["A", "B"], f"fr.vikidia.org|{line}": []}
    assert ("fr.wikipedia.org", 'insource:"Antoine V" Patagon*', "6") in asked
    assert [a[1] for a in asked if a[0] == "fr.vikidia.org"] == ['"Antoine V"']
    assert all(a[1].startswith("insource:") for a in asked
               if a[0] == "fr.wikipedia.org" and "6" in a[2])
    extra.append("C")
    sweep.check_names(state, settings, out, problems, False)
    assert len(out) == 1 and out[0].startswith('- "Antoine V" now appears on [C]'), out


if __name__ == "__main__":
    test_sweep()
    test_added_later()
    test_narrowed_name()
    print("OK")
