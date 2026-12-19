# Spidy

A polite website scraper with animated redback spiders.

Live: https://ashley-pettit.github.io/spidy/

- Crawls one page at a time, with a random 6 to 12 second wait after each page and a 2 minute break every 50 pages
- Follows robots.txt (switch on the main screen) and the sitemap
- Stops on the first block, waits 30 minutes, then carries on 50% slower; stops for good after 4 blocks
- Download results as Markdown, JSON or CSV

On GitHub Pages, pages are read through r.jina.ai (free, no key). Inside Claude, it uses the Parallel Search connector.

## Automatic runs

GitHub Actions runs `crawler/spidy_crawl.py` every night at about 2:15am Brisbane time. Jobs live in `schedules.json`:

```json
{"jobs": [{"id": "my-site", "name": "My site", "url": "https://www.example.com.au", "max_pages": 50,
  "frequency": "daily", "follow_robots": true, "use_sitemap": true}]}
```

- `frequency`: `daily`, `weekly` (with `"day": "mon"`), or `custom` (with `"every_days": 3`)
- Results land in `data/<id>/`: `pages.json`, `changes.json` (new, changed, gone), `history.json`, `latest.md`
- The Spidy page shows them under Automatic runs, and has a builder for new schedules
- Run now: Actions tab, "Spidy automatic runs", Run workflow
