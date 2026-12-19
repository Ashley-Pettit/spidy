# Spidy

A polite website scraper with animated redback spiders.

Live: https://ashley-pettit.github.io/spidy/

- Crawls one page at a time, with a random 6 to 12 second wait after each page and a 2 minute break every 50 pages
- Follows robots.txt (switch on the main screen) and the sitemap
- Stops on the first block, waits 30 minutes, then carries on 50% slower; stops for good after 4 blocks
- Download results as Markdown, JSON or CSV

On GitHub Pages, pages are read through r.jina.ai (free, no key). Inside Claude, it uses the Parallel Search connector.
