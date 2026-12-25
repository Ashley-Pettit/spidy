# Spidy

Give Spidy a website address. It reads the pages one at a time and saves all the words for you. There are also animated redback spiders.

## Get started

There's nothing to install.

1. [Open Spidy](https://ashley-pettit.github.io/spidy/).
2. Type in the website address and press **Start crawl**.
3. Leave the page open while it works. It goes slowly on purpose, so it doesn't annoy the website.
4. When it's done, press **Download Markdown** (best for AI), or **CSV** if you want it in Excel.

Only use it on websites you're allowed to copy from.

## Now ask Claude about it

Attach the file you downloaded to a chat with [Claude](https://claude.ai) (or another AI) and ask things like:

- "Summarise this website in one page."
- "Which pages talk about parking fees?"
- "List anything that looks out of date or contradicts another page."
- "Turn this into a list of common questions and answers."

## Stuck?

Paste this into Claude:

```
Read https://github.com/Ashley-Pettit/spidy and help me use Spidy, one step at a time. I'm not technical.
The website I want to read is: (put the address here)
```

---

# The nerdy bit

Everything below is for people who want to know how it works or change it.

## How it crawls

- Crawls one page at a time, with a random 6 to 12 second wait after each page and a 2 minute break every 50 pages
- Follows robots.txt (switch on the main screen) and the sitemap
- Stops on the first block, waits 30 minutes, then carries on 50% slower; stops for good after 4 blocks. A page that's refused twice is treated as private and skipped
- Visits each page once, even if the site links to it a few ways (`/about`, `/about/`, `/about?utm_source=...`)
- Scrapes are kept in your browser (IndexedDB), so a refresh doesn't lose them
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

Not sure how to write a schedule? The Spidy page has a builder, or ask Claude: "Write a Spidy schedules.json entry that checks https://www.example.com.au every Monday."
