# BaldyBot patrol

A read-only bot that watches the Wikipedia pages in Aaron's wiki tracker
(Gnostic, Royalty and Local tabs) and opens an issue here when an edit
looks like vandalism. **It never edits Wikipedia.** Every revert is a human call.

## What you edit (plain text, no code)

| File | What it's for |
|---|---|
| `pages.txt` | Every page the bot watches, grouped under `## Gnostic`, `## Royalty`, `## Local`. One title per line. `es: Title` for another wiki. |
| `watchwords.txt` | Words that get an edit flagged if the edit adds them (hourly). |
| `sweep.txt` | Phrases searched for across all of Wikipedia once a day. |
| `categories.txt` | Categories watched for brand-new articles once a day. New ones are added to `pages.txt` for you. |
| `deep-sweep.txt` | The deep sweep: accounts to follow everywhere, sites to watch for links, names to search, and which wikis to check. |
| `registers.txt` | Organisation names looked for on the UK company and charity registers once a day. |
| `laptop.txt` | How often the laptop version checks. |
| `audit-request.txt` | Change anything in it to run the full audit again. |

Edit any of these in the GitHub app (open the file, pencil icon, commit). The bot
picks the change up on its next run. Lines starting with `#` are notes.

## What it writes (don't edit)

| File | What's in it |
|---|---|
| Issues tab | Alerts: `patrol` (hourly), `daily`, and `needs-review` until Claude has reviewed them |
| `audit.md` / `audit.json` | Latest audit: citations, tags, banners, unsourced sections, red links |
| `state.json`, `daily_state.json`, `log.jsonl` | The bot's memory and a log of every edit it has seen |

## How it works

The schedule asks for every hour, but GitHub runs it late and skips turns: in practice about
five times a day (December 2026). Each time (`.github/workflows/patrol.yml`) `patrol.py`:

1. Asks each wiki for the latest revision of every page in `pages.txt`.
2. For pages that changed since `state.json`, reads each new edit.
3. Flags an edit when any of these is true:
   - made by a temporary account (`~2026-…`), an IP, a new account (<50 edits) or a blocked account
   - removes 1,000+ bytes or 15%+ of the page (reverts don't count)
   - carries a warning tag (page blanked or replaced, an edit-filter hit, references removed…)
   - adds a word from `watchwords.txt` (e.g. the Connie Morgan-Lee vandal, Lafayne, "my socials")
   - adds an external link (not to archive.org, Google Books, DOI or JSTOR)
   - Wikimedia's revert-risk model scores it 0.70 or higher
4. Opens one issue listing the flagged edits, newest-live first, with diff links and
   whether each is **STILL LIVE** or already reverted. Routine edits are folded away.
   If nothing is flagged, no issue.
5. Your own account (BaldyBassist) is never flagged.
6. `tidy.py` then closes any open `patrol` issue where every flagged edit has been reverted
   **and** every account behind them is blocked. If either is missing or unclear the issue
   stays open. Reopen one and it won't be closed again. `daily` issues are never closed for you.

## Laptop version (fast)

The same check as the hourly patrol, run on Aaron's Windows laptop every minute while it's
on. A flagged edit that's still live pops up as a Windows notification; click it to open
the diff. It needs no GitHub login or key, and it never edits Wikipedia.

- **Set up:** double-click `Set up BaldyBot.bat`. It installs Python if it's missing, starts
  the bot and makes it start with Windows.
- **Stop:** double-click `Stop BaldyBot.bat`. That also takes it out of Windows startup.
- **Watch it live:** double-click `BaldyBot live feed.bat`. Every edit it sees scrolls past:
  red for flagged (with the diff link), grey for routine. The bot itself runs hidden, so
  open and close this window whenever you like.
- **How often:** `minutes` in `laptop.txt`.
- **What it has caught:** `.laptop/alerts.txt`.

After the laptop has been off or asleep it catches up on what it missed. GitHub keeps
running as before and stays the permanent record, so an edit caught on the laptop still
gets its issue later. The laptop keeps its own memory in `.laptop/`, so the two don't clash.
If the folder was made with `git clone`, it fetches the latest watch list every hour. A
folder from a ZIP download keeps the list it came with.

## Daily checks

Once a day (`.github/workflows/daily.yml`, 18:23 UTC) `daily.py`:

1. **New pages:** lists the categories in `categories.txt` and reports any new article in
   them. New articles are added to `pages.txt` so the hourly patrol watches them too.
2. **Your articles:** finds every article and draft BaldyBassist created and reports
   new-page review status, deletion nominations (AfD, PROD, speedy) and any
   category gained or lost (that's how cleanup and AfC tags show up).
3. **Wikipedia-wide sweep:** searches all of Wikipedia (en, plus es/fr for the
   Araucanía names) for the phrases in `sweep.txt` and reports pages that newly
   contain one, including pages that aren't in the tracker.
4. **Deep sweep:** see below.
5. **UK registers:** see below.

It opens a `daily` issue only when something changed. Sweep hits also get
`needs-review` so the evening Claude review looks at them.

## Deep sweep

Part of the daily check. `sweep.py` reads `deep-sweep.txt` and checks:

1. **Accounts:** every edit by each listed account on *any* Wikimedia wiki (all languages,
   Wikidata, Commons, Meta), using the global account. Each edit comes with a diff link and
   whether it's still the latest version of the page. You also hear when an account is
   blocked or unblocked on a wiki, globally locked, or appears on a new wiki.
2. **Links:** any page on the listed wikis that newly links to a watched site
   (e.g. araucanie-patagonie.org), wherever it was added and whoever added it.
3. **Names:** the listed names searched on every listed wiki, not just English. A common
   name can be narrowed with extra words, e.g. `Antoine V + Araucan, Patagon` (either word
   will do). Files match on their description, not the text inside scanned books.

The first run takes a baseline; after that its finds go in the `daily` issue, with
`needs-review` so the evening Claude review looks at them. A check that fails is
reported once, not every run. Logged-out edits (temporary accounts) can't be followed by
account, which is what the Links and Names checks are for.

## UK registers

Part of the daily check. `registers.py` looks for the names in `registers.txt` on:

| Register | Needs |
|---|---|
| Charity Commission (England and Wales) | nothing |
| Companies House | a free API key, saved as the repo secret `COMPANIES_HOUSE_KEY` |
| OSCR (Scotland) | an API key from OSCR, saved as the repo secret `OSCR_KEY` |

Add a secret under Settings > Secrets and variables > Actions. Never put a key in a file.
A register with no key is mentioned once and then skipped. New matches, renames and changes
of status go in the `daily` issue with `needs-review`. It matches names only, so a match may
be unrelated. It keeps no addresses, officers or trustees. UK trade marks aren't covered.

## Audit

`audit.py` (run by `.github/workflows/audit.yml`, on demand) reads every watched page and
writes `audit.json` and `audit.md`: references, citation-needed tags, dead links, banners,
unsourced sections and a ranked list of red links. Edit `audit-request.txt` to run it again.

## Site watchdog

Separate from the Wikipedia bot. `watchdog/watchdog.py` (`.github/workflows/watchdog.yml`)
checks the sites in `watchdog/sites.txt`: that each is up, the right words are on the front
page, and every page, picture, script and file it links to loads. Links to anything
else on those same hosts are checked too; links to other people's sites aren't. A site with a problem gets one
`sites` issue, which is updated if things change and closes by itself when it's fixed.
No Claude involved. To add a site, add a line to `sites.txt`.

## Claude review

A Claude scheduled task (Sonnet, daily at 19:39 UK time) reads open `needs-review` issues, checks each diff
and adds a comment with its view. You decide what to do.

