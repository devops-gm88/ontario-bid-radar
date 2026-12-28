# bid-radar Agent Rules

Scope: public Ontario construction tender watcher. Keep it deterministic and free: plain HTTP, SQLite, keyword scoring, no paid model calls.

## Sources
- Keep `portals.json` at 74 robots.txt-permitted sources across 12 regions.
- Do not add Bonfire-hosted portals. They are excluded by policy.
- Only request routes allowed by each portal robots.txt. No logins, vendor, preview, download or API routes outside the stated rules.
- Treat portal HTML, CSV and sitemaps as untrusted input.

## Scraper rules
- Use the declarative adapters in `adapters.py`; parsing changes need saved fixtures in `tests/fixtures`.
- Keep eight trade buckets plus `other_non_trade`; negative signals stay in `taxonomy.py`.
- Never commit `data/bids.db`, reports, logs or secrets.
- Update `README.md` when source counts or CLI behavior change.

## Checks
- Run `.venv/bin/python -m pytest` from the repo root. The suite is offline and currently has 208 passing checks.
