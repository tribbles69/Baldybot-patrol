"""Offline test: the 26 Dec Araucanía edit, seen by the laptop version within a minute."""
import json, os, shutil, sys, tempfile, threading, time
import xml.dom.minidom as minidom
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
import laptop, patrol  # noqa: E401,E402

PAGE = "Kingdom of Araucanía and Patagonia"
OLD, BAD = 1390271372, 1393436731
REVS = [{"revid": OLD, "parentid": 1390270866, "user": "AndyTheGrump", "size": 16618,
         "timestamp": "2026-12-08T14:07:35Z", "comment": "", "tags": ["mw-undo"]},
        {"revid": BAD, "parentid": OLD, "user": "~2026-66761-01", "temp": True, "size": 16640,
         "timestamp": "2026-12-26T21:32:20Z", "comment": "Added some content", "tags": []}]
now = {"rev": OLD, "down": False}


def fake_api(wiki, **p):
    if now["down"]:
        raise OSError("no wifi")
    if p.get("prop") == "info":
        return {"query": {"pages": [{"title": PAGE, "lastrevid": now["rev"]}]}}
    if p.get("prop") == "revisions":
        return {"query": {"pages": [{"revisions": [r for r in REVS if r["revid"] <= now["rev"]]}]}}
    if p.get("action") == "compare":
        return {"compare": {"body": 'class="diff-addedline"><div>a &lt;b&gt; &amp; "c"</div></td>'}}
    return {"query": {"users": []}}


def setup():
    tmp = tempfile.mkdtemp()
    shutil.copy(os.path.join(HERE, "..", "watchwords.txt"), tmp)
    open(os.path.join(tmp, "pages.txt"), "w", encoding="utf-8").write(f"## Royalty\n{PAGE}\n")
    patrol.ROOT, laptop.HOME = tmp, os.path.join(tmp, ".laptop")
    os.makedirs(laptop.HOME)
    pops = []
    laptop.popup = lambda *a: pops.append(a)
    return pops


def test_alert():
    pops, real = setup(), patrol.api
    patrol.api, patrol.revert_risk = fake_api, lambda w, r: None
    laptop.run_once()
    assert pops == [], "first check is only a baseline"
    now["rev"], now["down"] = BAD, True
    laptop.run_once()
    assert pops == [], "wifi down: nothing yet"
    now["down"] = False
    laptop.run_once()
    assert len(pops) == 1 and pops[0][0] == PAGE + " (en)", pops
    assert "temporary account" in pops[0][1][0] and f"diff={BAD}&oldid={OLD}" in pops[0][2]
    minidom.parseString(laptop.toast_xml(*pops[0]))      # valid even with < > & "
    laptop.run_once()
    assert len(pops) == 1, "never the same edit twice"
    assert str(BAD) in open(laptop.home("alerts.txt"), encoding="utf-8").read()
    lines, pos = laptop.read_feed(0)
    assert any("FLAG" in x and PAGE in x for x in lines) and any(f"diff={BAD}" in x for x in lines)
    assert any("ERROR" in x for x in lines), "wifi drop shows in the feed"
    assert all("[1;91m" in laptop.paint(x) for x in lines if "FLAG" in x), "flags are red"
    assert laptop.read_feed(pos) == ([], pos), "nothing repeated"
    assert laptop.read_feed(pos + 999)[0] == lines, "starts over after a rollover"
    assert "1 pages. Watching" in laptop.status_line()
    open(laptop.home("status.txt"), "w").write("1000 1")
    assert "No check since" in laptop.status_line()
    patrol.api = real


def test_flood_and_reverted():
    pops = setup()
    e = {"title": "T", "wiki": "en.wikipedia.org", "user": "u", "revid": 2, "parentid": 1,
         "delta": 1, "reasons": ["x"], "excerpt": "", "comment": "", "still_live": True,
         "reverted": False}
    laptop.announce([{**e, "still_live": False}, {**e, "reverted": True}])
    assert pops == [], "already dealt with: no pop-up"
    laptop.announce([e] * 5)
    assert len(pops) == 1 and pops[0][0] == "5 edits to check"


def test_busy_wiki_is_not_a_deleted_page():
    setup()
    real, nap = patrol.http_json, time.sleep
    patrol.http_json = lambda *a, **k: {"error": {"code": "maxlag"}}
    patrol.time.sleep = lambda s: None
    state = {f"en.wikipedia.org|{PAGE}": OLD}
    _, _, problems = patrol.check(patrol.load_pages(), state, [])
    patrol.http_json, patrol.time.sleep = real, nap
    assert problems and state[f"en.wikipedia.org|{PAGE}"] == OLD, state


def test_one_copy_and_stop():
    pops = setup()
    patrol.api = fake_api
    now["rev"] = OLD
    t = threading.Thread(target=laptop.loop, daemon=True)
    t.start()
    time.sleep(1.5)
    assert laptop.take_lock() is None, "second copy refused"
    assert pops and pops[0][0] == "BaldyBot is on patrol"
    laptop.stop() if os.name != "nt" else open(laptop.home("stop"), "w").close()
    t.join(5)
    assert not t.is_alive()


if __name__ == "__main__":
    test_alert(); test_flood_and_reverted(); test_busy_wiki_is_not_a_deleted_page()
    test_one_copy_and_stop()
    print("OK")
