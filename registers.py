#!/usr/bin/env python3
"""BaldyBot UK register check (read-only). Run by daily.py once a day.

Looks for the names in registers.txt on:
  Companies House             needs the repo secret COMPANIES_HOUSE_KEY
  Charity Commission (E&W)    the public daily extract, no key
  OSCR (Scotland)             needs the repo secret OSCR_KEY

Anything not seen before is reported, including matches already on a register
the first time it is read. A register with no key is mentioned once, then
skipped quietly. Only organisation names, numbers, status and dates are kept:
no addresses, officers or trustees.

`python registers.py --dry-run` prints what it finds and saves nothing.
"""
import base64
import codecs
import io
import json
import os
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import zipfile

import patrol
import sweep

SETTINGS = "registers.txt"
HEAD = "UK companies and charities"
CH_API = "https://api.company-information.service.gov.uk/search/companies"
CH_PAGE = "https://find-and-update.company-information.service.gov.uk/company/"
CC_DATA = ("https://ccewuksprdoneregsadata1.blob.core.windows.net/data/json/"
           "publicextract.{}.zip")
OSCR_API = "https://oscrapi.azurewebsites.net/api/all_charities?page={}"
MAX_PAGES = 200


class NoKey(Exception):
    """The register needs a key that hasn't been added."""


def fold(text):
    """Lower case, no accents, punctuation as single spaces."""
    text = unicodedata.normalize("NFKD", text or "")
    text = "".join(c for c in text if not unicodedata.combining(c)).casefold()
    return " ".join(re.findall(r"[^\W_]+", text))


def read_names():
    path = os.path.join(patrol.ROOT, SETTINGS)
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        return [s for s in (ln.strip() for ln in f) if s and not s.startswith("#")]


def matches(names, *texts):
    """The first watched name found as whole words in any of the texts."""
    for text in texts:
        padded = f" {fold(text)} "
        for n in names:
            if fold(n) and f" {fold(n)} " in padded:
                return n
    return None


def fetch(url, headers=None, tries=3, timeout=180):
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": patrol.UA, **(headers or {})})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code in (400, 401, 403, 404) or i == tries - 1:
                raise
        except OSError:
            if i == tries - 1:
                raise
        time.sleep(5 * (i + 1))


def stream_records(fileobj, size=1 << 20):
    """Yield the objects of a big JSON array without loading it all."""
    text = codecs.getreader("utf-8-sig")(fileobj)
    dec, buf, end = json.JSONDecoder(), "", False
    while True:
        buf = buf.lstrip(" \r\n\t[,")
        if buf.startswith("]"):
            return
        try:
            obj, used = dec.raw_decode(buf)
        except ValueError:
            if end:
                raise ValueError("the data file is cut short or not JSON") from None
            chunk = text.read(size)
            end = not chunk
            buf += chunk
            continue
        yield obj
        buf = buf[used:]


# Each check returns {key: {"name", "matched", "status", "date", "url"}}
def companies_house(names):
    key = os.environ.get("COMPANIES_HOUSE_KEY", "").strip()
    if not key:
        raise NoKey("COMPANIES_HOUSE_KEY")
    auth = {"Authorization": "Basic " + base64.b64encode(f"{key}:".encode()).decode()}
    found = {}
    for n in names:
        q = urllib.parse.urlencode({"q": n, "items_per_page": 100})
        data = json.loads(fetch(f"{CH_API}?{q}", auth, timeout=60))
        for c in data.get("items", []):
            # the snippet carries a former name when that is what matched
            hit = matches(names, c.get("title"), c.get("snippet"))
            if hit:
                found[c["company_number"]] = {
                    "name": c.get("title", "?"), "matched": hit,
                    "status": c.get("company_status") or "status not given",
                    "date": c.get("date_of_creation") or "",
                    "url": CH_PAGE + c["company_number"]}
        time.sleep(0.5)
    return found


def charity_commission(names):
    found = {}
    for table in ("charity", "charity_other_names"):
        raw = fetch(CC_DATA.format(table))
        count = 0
        with zipfile.ZipFile(io.BytesIO(raw)) as z, z.open(z.namelist()[0]) as f:
            for r in stream_records(f):
                count += 1
                hit = matches(names, r.get("charity_name"))
                if not hit:
                    continue
                num = str(r.get("registered_charity_number"))
                if r.get("linked_charity_number"):
                    num += f"-{r['linked_charity_number']}"
                found.setdefault(num, {
                    "name": r["charity_name"], "matched": hit,
                    "status": r.get("charity_registration_status") or "other name on the register",
                    "date": (r.get("date_of_registration") or "")[:10],
                    "url": "https://register-of-charities.charitycommission.gov.uk/"})
        if count < 1000:  # a real extract has hundreds of thousands
            raise ValueError(f"the {table} extract held only {count} records")
    return found


def oscr(names):
    key = os.environ.get("OSCR_KEY", "").strip()
    if not key:
        raise NoKey("OSCR_KEY")
    found, page, last = {}, 1, 1
    while page <= last:
        d = json.loads(fetch(OSCR_API.format(page), {"x-functions-key": key}))
        last = int(d["totalPages"])
        if last > MAX_PAGES:
            raise ValueError(f"unexpected page count {last}")
        for r in d["data"]:
            hit = matches(names, r.get("charityName"), r.get("knownAs"))
            if hit:
                found[r["charityNumber"]] = {
                    "name": r["charityName"], "matched": hit,
                    "status": r.get("charityStatus") or "status not given",
                    "date": (r.get("registeredDate") or "")[:10],
                    "url": "https://www.oscr.org.uk/about-charities/search-the-register/"}
        page += 1
    return found


REGISTERS = [("Companies House", companies_house),
             ("Charity Commission", charity_commission),
             ("OSCR (Scotland)", oscr)]


def run(state):
    """state is the dict kept under "registers" in daily_state.json.
    Returns (items to report, problems)."""
    names, out, problems = read_names(), [], []
    if not names:
        return out, problems
    seen = state.setdefault("seen", {})
    for label, check in REGISTERS:
        try:
            found = check(names)
        except NoKey as e:
            sweep.note_failure(state, label, f"{label} isn't being checked yet: add the "
                               f"repo secret {e} to switch it on", problems)
            continue
        except Exception as e:  # noqa: BLE001
            sweep.note_failure(state, label, f"{label} check failed: {e}", problems)
            continue
        sweep.clear_failure(state, label)
        first = label not in seen
        known = seen.setdefault(label, {})
        for num, r in sorted(found.items()):
            old = known.get(num)
            text = f"[{r['name']}]({r['url']}), {label} no. {num}"
            if old is None:
                out.append(f"- {text}: {r['status']}"
                           + (f", registered {r['date']}" if r["date"] else "")
                           + f" (matched \"{r['matched']}\")"
                           + (" — already there when this check started" if first else ""))
            elif old["status"] != r["status"]:
                out.append(f"- {text}: now {r['status']} (was {old['status']})")
            elif old["name"] != r["name"]:
                out.append(f"- {text}: renamed (was {old['name']})")
            known[num] = {"name": r["name"], "status": r["status"]}
    return out, problems


if __name__ == "__main__":
    if "--dry-run" not in sys.argv:
        sys.exit("Run by daily.py. Use --dry-run to try it on its own.")
    items, probs = run({})
    print("\n".join(items) or "No matches.")
    print("\n".join("Problem: " + p for p in probs))
    sys.exit(any("failed" in p for p in probs))
