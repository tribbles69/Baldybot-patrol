# BaldyBot patrol

A read-only bot that watches the Wikipedia pages in Aaron's wiki tracker
(Gnostic, Royalty and Local tabs) and opens an issue here when an edit
looks like vandalism. **It never edits Wikipedia.** Every revert is a human call.

## How it works

Every hour (`.github/workflows/patrol.yml`) `patrol.py`:

1. Asks each wiki for the latest revision of every page in `pages.json`.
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

## Daily checks

Once a day (`.github/workflows/daily.yml`, 18:23 UTC) `daily.py`:

1. **New pages:** lists the categories in `daily.json` and reports any new article in
   them. New articles are added to `pages.json` so the hourly patrol watches them too.
2. **Your articles:** finds every article and draft BaldyBassist created and reports
   new-page review status, deletion nominations (AfD, PROD, speedy) and any
   category gained or lost (that's how cleanup and AfC tags show up).
3. **Wikipedia-wide sweep:** searches all of Wikipedia (en, plus es/fr for the
   Araucanía names) for the phrases in `daily.json` and reports pages that newly
   contain one, including pages that aren't in the tracker.

It opens a `daily` issue only when something changed. Sweep hits also get
`needs-review` so the evening Claude review looks at them.

## Audit

`audit.py` (run by `.github/workflows/audit.yml`, on demand) reads every watched page and
writes `audit.json` and `audit.md`: references, citation-needed tags, dead links, banners,
unsourced sections and a ranked list of red links. Edit `audit-request.txt` to run it again.

## Claude review

A Claude scheduled task (Sonnet, daily at 19:39 UK time) reads open `needs-review` issues, checks each diff
and adds a comment with its view. You decide what to do.

## Changing what's watched

- Add or remove pages in `pages.json` (`wiki` is the domain, `title` the exact page title).
- Add words to `watchwords.txt`.
- Run it by hand: Actions → BaldyBot patrol → Run workflow.

The first run only takes a baseline, so alerts start from the second run.
