"""Offline tests for the site watchdog, against small local sites."""
import http.server, os, sys, threading
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "watchdog"))
import watchdog as w  # noqa: E402

H = "text/html"
FILES = {
    "/a/": (H, '<title>Alpha</title><a href="p.html#x">p</a><img src="ok.png"><a href="/b/old/">b</a>'
               '<a href="https://example.com/x">out</a><a href="mailto:a@b.c">m</a>'
               '<link rel="canonical" href="/a/nope"><a href="/other/">not ours</a>'),
    "/a/p.html": (H, '<a href="./">home</a><a href="gone.html">x</a><script src="app.js"></script>'),
    "/a/ok.png": ("image/png", "x"),
    "/a/app.js": (H, "<title>front page instead</title>"),
    "/b/": (H, "<title>Beta</title>"),
}


class S(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        hit = FILES.get(self.path)
        self.send_response(200 if hit else 404)
        self.send_header("Content-Type", hit[0] if hit else H)
        self.end_headers()
        self.wfile.write((hit[1] if hit else "no").encode())

    def log_message(self, *a):
        pass


srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), S)
threading.Thread(target=srv.serve_forever, daemon=True).start()
B = f"http://127.0.0.1:{srv.server_port}"
w.RETRY_WAIT = w.PAUSE = 0
w.time.sleep = lambda s: None
roots = [B + "/a/", B + "/b/"]

got = w.check_site("A", B + "/a/", "Alpha", roots)
assert len(got) == 3, got
assert any("/b/old/ not found (404)" in g for g in got)          # link across to our other site
assert any("/a/gone.html not found" in g and "p.html" in g for g in got)
assert any("/a/app.js missing" in g for g in got)                # 200, but not the file
assert w.check_site("B", B + "/b/", "Beta", roots) == []
assert "isn't on it any more" in w.check_site("B", B + "/b/", "Gamma", roots)[0]
assert "site is down" in w.check_site("C", B + "/c/", "", roots)[0]
assert "site is down" in w.check_site("D", "http://127.0.0.1:1/", "", roots)[0]

calls = []
w.gh = lambda path, method="GET", fields=(): calls.append((method, path)) or {}
def run(problems, issues):
    calls.clear(); w.update_issues({"A": problems}, issues); return list(calls)
same = {"number": 5, "title": "Site problem: A", "body": w.body_for("A", ["x"])}
assert run([], []) == []
assert run(["x"], []) == [("POST", "issues")]
assert run(["x"], [same]) == []                                  # no repeat pings
assert run(["y"], [same]) == [("PATCH", "issues/5")]
assert run([], [same]) == [("POST", "issues/5/comments"), ("PATCH", "issues/5")]
assert len(w.load_sites()) >= 1
print("OK")
