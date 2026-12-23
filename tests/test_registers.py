"""Offline test of the UK register check with fake registers."""
import io, json, os, sys, tempfile, zipfile
HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, ".."))
import patrol     # noqa: E402
import registers  # noqa: E402

DAY = {"n": 1}
FILL = [{"charity_name": f"Village Hall [{i}], \"Oban\"", "registered_charity_number": i}
        for i in range(1500)]


def zipped(rows):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("x.json", b"\xef\xbb\xbf" + json.dumps(rows, ensure_ascii=False).encode())
    return b.getvalue()


def fake_fetch(url, headers=None, **_):
    d = DAY["n"]
    if "company-information" in url:
        assert headers["Authorization"] == "Basic azo="   # "k:"
        items = [{"title": "ARAUCARIA TREES LTD", "company_number": "1"},
                 {"title": "OLD NAME LTD", "snippet": "ARAUCANIA LTD", "company_number": "2",
                  "company_status": "active" if d < 3 else "dissolved"}]
        if d >= 2:
            items.append({"title": "ORDER OF QUEEN LAURE THERESE CIC", "company_number": "3",
                          "company_status": "active", "date_of_creation": "2027-01-04",
                          "address_snippet": "1 Private Road"})
        return json.dumps({"items": items}).encode()
    if "publicextract" in url:
        if d == 3:
            raise OSError("down")
        extra = [{"charity_name": "Amis de l’Araucanie", "registered_charity_number": 9999,
                  "charity_registration_status": "Registered",
                  "date_of_registration": "2027-01-05T00:00:00"}]
        return zipped(FILL + (extra if d >= 2 and "other_names" not in url else []))
    assert headers["x-functions-key"] == "o"
    page = int(url.split("=")[-1])
    row = {"charityName": "Friends", "knownAs": "Order of the Southern Star",
           "charityNumber": "SC1", "charityStatus": "Active"}
    return json.dumps({"totalPages": 2, "data": [row] if page == 2 and d >= 2 else []}).encode()


def test_registers():
    patrol.ROOT = tempfile.mkdtemp()
    with open(os.path.join(patrol.ROOT, "registers.txt"), "w", encoding="utf-8") as f:
        f.write("# note\nAraucania\nAraucanie\nLaure-Thérèse\nOrder of the Southern Star\n")
    registers.fetch, registers.time.sleep = fake_fetch, lambda s: None
    state = {}
    os.environ.pop("COMPANIES_HOUSE_KEY", None)
    os.environ.pop("OSCR_KEY", None)
    out, probs = registers.run(state)
    assert out == [] and len(probs) == 2 and "COMPANIES_HOUSE_KEY" in probs[0]
    assert registers.run(state) == ([], [])          # missing keys are mentioned once
    os.environ.update(COMPANIES_HOUSE_KEY="k", OSCR_KEY="o")
    out, probs = registers.run(state)
    assert len(out) == 1 and "OLD NAME" in out[0] and "already there" in out[0] and not probs
    DAY["n"] = 2
    out, probs = registers.run(state)
    print("\n".join(out))
    assert len(out) == 3 and not any("already there" in o for o in out)
    assert "registered 2027-01-04" in out[0] and "9999" in out[1] and "SC1" in out[2]
    assert "Private Road" not in json.dumps([out, state])
    assert registers.run(state) == ([], [])
    DAY["n"] = 3
    out, probs = registers.run(state)
    assert "now dissolved (was active)" in out[0] and "Charity Commission check failed" in probs[0]
    assert registers.run(state) == ([], [])          # a failure is reported once
    DAY["n"] = 2
    out, probs = registers.run(state)
    assert not probs and len(out) == 1 and "now active" in out[0]   # charity isn't re-reported


if __name__ == "__main__":
    test_registers()
    print("OK")
