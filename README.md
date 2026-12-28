# Ontario Construction Bid Radar

A deterministic public tender watcher for Ontario municipal, provincial transit,
and federal construction portals. It reads the public bid pages that each portal
already publishes, classifies every open bid into a small trade bucket, stores the result
in SQLite, tracks new bids and closing date moves, renders a Markdown digest, and
pushes a short ntfy alert only when new or changed trade bids appear.

No paid model calls, no logins, no scraping behind authentication. Fetching and
classification are plain HTTP plus keyword scoring, so a full run costs nothing
and produces the same output for the same input.

## Verified portals

Wave 2 recon was run on 2026-12-17 against public pages only, no account used.
`portals.json` now enables 74 sources across 12 regions: 71 Bids&Tenders portals,
the City of Toronto CKAN Open Data API, the Metrolinx public MERX listings and
the CanadaBuys Ontario open tender CSV.

The original 2026-12-13 recon covered six portals:

- Oakville, halton, oakville.bidsandtenders.ca: 12 open bids.
- Burlington, halton, burlington.bidsandtenders.ca: 5 open bids.
- Halton Region, halton, haltonregion.bidsandtenders.ca: 14 open bids.
- Mississauga, peel, mississauga.bidsandtenders.ca: 10 open bids.
- Brampton, peel, brampton.bidsandtenders.ca: 12 open bids.
- Hamilton, hamilton, hamilton.bidsandtenders.ca: 21 open bids.

All six served the sitemap and every detail page to a plain HTTP client with a
browser User Agent. 74 pages fetched, 0 errors, 0 blocks.

Notes from the recon:

- `halton.bidsandtenders.ca` does not exist (HTTP 404 on every route). The Region
  of Halton publishes at `haltonregion.bidsandtenders.ca`, which is what the
  config uses.
- The listing pages are script driven and show no server rendered table, and the
  old list routes redirect to login. The sitemap each portal publishes is the
  clean public index: one `<loc>` per open bid detail page.
- Each portal `robots.txt` allows `/Tender/Detail/` and disallows `/Tender/Preview`,
  `/Module/Tenders/API/`, login, vendor, order and submission routes. Only allowed
  routes are requested.
- Fields available on every detail page: bid number, bid name, bid status,
  published date, closing date, question deadline, bid classification, bid type,
  description, category list, submission type. Plan takers and award history are
  not public and are not collected.
- All six answered a plain HTTP client with a browser User Agent. No portal
  blocked the run, so no browser automation is needed.

## Layout

```
bid-radar/
  portals.json     declarative portal config (name, region, url, adapter)
  taxonomy.py      keyword classifier, 8 trade buckets plus other_non_trade
  adapters.py      sitemap and detail page parsing, closing date normalisation
  store.py         SQLite storage, change detection, alert and digest queries
  radar.py         CLI: fetch, reclassify, digest and export-open-bids
  export_open_bids.py  sanitized open tender JSON for the public site
  notify.py        ntfy alert for new or changed trade bids, dry run support
  scripts/         run_daily.sh, the daily fetch, digest and alert job
  tests/           pytest suite over saved fixtures, no network needed
  data/            bids.db and alert state, gitignored
  .github/         pytest CI plus the daily open bids workflow
```

## Usage

Python 3.10 or newer is required because of the parser dependency. Run from
this folder inside a virtual environment:

```bash
python -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python radar.py fetch
.venv/bin/python radar.py digest --days 14
.venv/bin/python radar.py digest --region halton --trade paving_sitework
.venv/bin/python radar.py reclassify
.venv/bin/python radar.py export-open-bids --out /tmp/open-bids.json
```

`fetch` prints one line per portal and a totals line:
`portals, fetched, new, changed, trade, filtered_trade, errors`.
`digest` prints Markdown, or writes it to a file with the out option.
`reclassify` re-runs the current taxonomy over every stored row and updates
`trade_bucket` in place, without a network request, so new rules apply to rows
fetched before the change.
`export-open-bids` reads the database read only, strips contact details and
writes the sanitized open tender JSON used by the public site. The daily GitHub
Actions workflow runs `fetch`, then `reclassify`, then the export, and uploads
the result to Cloudflare R2.

`data/bids.db` holds the state. Delete the file for a clean first run.

## Trade buckets

`paving_sitework`, `concrete_masonry`, `mechanical_hvac`, `electrical`,
`roofing_envelope`, `landscaping_snow`, `janitorial_facilities`,
`gc_renovations`, plus `other_non_trade` for IT, consulting, HR, legal,
insurance and other non construction work.

Scoring is keyword based and deterministic. Each bucket has strong keywords
(domain specific wording) and weak keywords (generic wording). A strong keyword in
the title scores 3, a weak keyword in the title 2, a strong keyword in the public
category list 1 with a cap of 2, and a strong keyword in the description 1 with a
cap of 3. Weak keywords outside the title are ignored, because the portal
category field is a broad commodity tree and descriptions are mostly submission
boilerplate. The same category tree is also excluded from the non trade score, so
sibling nodes such as vending and food services cannot push a real construction
bid out of its trade. A bucket needs a score of 3 to win, so no trade is created
from category or description noise alone. Highest score wins, ties fall back to
the declared bucket order, and `other_non_trade` wins any tie with a trade bucket
so the digest stays clean. A portal tag of `Construction` is accepted as a work
type hint when the title has no pure service signal, which rescues generic
construction titles such as an open construction source list. Every
classification is reproducible from the same text.

## Negative signals

Three wording groups suppress a trade even when a keyword would otherwise score
it: goods only tenders ("supply of", "supply and delivery", "supply only"),
strategy or study tenders ("management strategy", "feasibility study"), and
advisory service titles ("consulting services", "engineering services",
"detailed design", "contract administration"). The goods and study signals are
ignored when the title names construction or installation work, so "supply and
delivery of asphalt pavement with installation" stays a paving bid while "supply
of de icing material" does not. Advisory service wording is not cancelled by a
project word such as retrofit, because the title names the service itself. A
suppressed result reports `other_non_trade`, the signal in `suppressed_by`, and
the trade it replaced in `runner_up`, so false negatives are easy to audit.

## Change tracking

Bids are keyed by `(portal, bid_id)` where `bid_id` is the stable GUID from the
public detail URL, with the human bid number stored separately. Each run records:

- `NEW` when the key is seen for the first time
- `CLOSING_CHANGED` when the normalised closing timestamp moves
- `STATUS_CHANGED` when the portal status text flips

History lives in the `changes` table with old and new values plus a timestamp.

## Tests

```bash
python -m pytest
```

The suite uses real pages saved during recon, so it runs offline. Coverage:
page and sitemap parsing, closing date conversion, trade classification,
duplicate suppression, closing date and status change detection, digest grouping
and filters, and fetch idempotency across two consecutive runs. CI runs the
same suite on Python 3.12 for every push and pull request. The open bids
export adds offline coverage for the schema, privacy filters and link allowlist.

## Alerts and schedule

`notify.py` reads the last run's `NEW` and `CLOSING_CHANGED` events for bids that
are still open trade work, renders at most 10 short lines, and posts them to an
ntfy endpoint taken from the environment:

- `BID_RADAR_NTFY_URL`: full topic URL
- `BID_RADAR_NTFY_TOPIC` and optional `BID_RADAR_NTFY_BASE`: topic and base
- `BID_RADAR_NTFY_CONFIG`: a JSON file with `ntfy_url` or `ntfy_topic`

`--dry-run` prints the exact title and body without sending. No endpoint means
no alert and a zero exit, so a fetch never fails for a missing topic. A state
file next to the database remembers the last check, which stops a daily run from
repeating yesterday's alert. `scripts/run_daily.sh` chains fetch, a dated digest
in `reports/` and the alert, and is the entry point used by a launchd calendar
job at 07:15.

## Limits

- The sitemap is the published public index. If a portal stops publishing it or
  starts listing closed bids, the parser will report fewer or older rows; check
  the fetch totals after any change.
- Closing dates are converted with the America/Toronto zone, which is correct for
  every portal here.
- Bid documents, plan takers and award results are behind a vendor account and
  are deliberately out of scope.

## License

MIT, 2026 SK Saimon. See LICENSE.
