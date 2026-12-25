"""Spidy scheduled crawler.

Runs in GitHub Actions. Reads schedules.json, works out which jobs are due
(daily, weekly or every N days, Brisbane time), crawls each one politely and
saves what's new, changed or gone under data/<job id>/.

Same manners as the Spidy page:
- one page at a time, a random 6 to 12 second wait after each page
- a 2 minute break every 50 pages
- follows robots.txt (unless the job turns it off) and its crawl delay
- stops on the first block and keeps what it read; the next run goes 50% slower; after 4 blocks in a row the job stops for good
- a page that's refused on two runs is treated as private and left alone, so it can't stop the rest
"""
import argparse, datetime as dt, gzip, hashlib, html, json, os, random, re, sys, time
import urllib.error, urllib.parse, urllib.request, urllib.robotparser
from html.parser import HTMLParser
from zoneinfo import ZoneInfo

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")
TZ = ZoneInfo("Australia/Brisbane")
UA = "SpidyBot/1.0 (+https://ashley-pettit.github.io/spidy/)"
DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
SKIP_EXT = re.compile(r"\.(pdf|jpe?g|png|gif|webp|svg|zip|docx?|xlsx?|pptx?|mp4|mp3|wav|ico|css|js|xml|rss|json|csv|txt|ics|dmg|exe)$", re.I)
# "Protected by reCAPTCHA" is on lots of ordinary contact pages, so a captcha only counts when the page is asking for one
BLOCK_RX = re.compile(r"access denied|content unavailable|been blocked|access from automated|too many requests|verify (that )?you are (a )?human|(complete|solve) (the|a|this) captcha to|rate limit(ed| exceeded)", re.I)
MAX_BLOCKS = 4
MAX_TEXT = 150_000
RUN_BUDGET = 5 * 3600  # stay well inside the 6 hour Actions limit
DRY = os.environ.get("SPIDY_FAST") == "1"  # tests only: tiny waits


def now():
    return dt.datetime.now(TZ)


def load(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def save(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def slug(s):
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:60] or "job"


# ---------- page text ----------
class Page(HTMLParser):
    SKIP = {"script", "style", "noscript", "svg", "template", "iframe"}
    BLOCK = {"p", "div", "section", "article", "li", "ul", "ol", "br", "tr", "table", "h1", "h2", "h3", "h4", "h5", "h6", "header", "footer", "nav", "main", "aside", "blockquote", "pre", "dd", "dt"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out, self.links, self.title, self.skip, self.in_title = [], [], "", 0, False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag in self.SKIP:
            self.skip += 1
        elif tag == "title":
            self.in_title = True
        elif tag == "a" and a.get("href"):
            self.links.append(a["href"])
        if tag in self.BLOCK:
            self.out.append("\n")
        if tag in ("h1", "h2", "h3"):
            self.out.append("#" * int(tag[1]) + " ")
        if tag == "li":
            self.out.append("- ")

    def handle_endtag(self, tag):
        if tag in self.SKIP and self.skip:
            self.skip -= 1
        elif tag == "title":
            self.in_title = False
        if tag in self.BLOCK:
            self.out.append("\n")

    def handle_data(self, d):
        if self.in_title:
            self.title += d
        elif not self.skip:
            self.out.append(d)

    def text(self):
        t = "".join(self.out)
        t = re.sub(r"[ \t\r\f\v]+", " ", t)
        t = re.sub(r" *\n *", "\n", t)
        t = re.sub(r"\n-\s*\n+", "\n- ", t)
        t = re.sub(r"(#+) *\n+", r"\1 ", t)
        return re.sub(r"\n{3,}", "\n\n", t).strip()


# ---------- fetching ----------
class Blocked(Exception):
    pass


def fetch(url, timeout=30):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.5", "Accept-Encoding": "gzip"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read(8_000_000)
            if r.headers.get("Content-Encoding") == "gzip" or raw[:2] == b"\x1f\x8b":
                raw = gzip.decompress(raw)
            ctype = r.headers.get("Content-Type", "")
            enc = r.headers.get_content_charset() or "utf-8"
            return r.status, ctype, raw.decode(enc, "replace"), r.geturl()
    except urllib.error.HTTPError as e:
        if e.code in (401, 403, 429, 503):
            raise Blocked(f"HTTP {e.code}")
        return e.code, "", "", url


def norm(href, base):
    try:
        u = urllib.parse.urljoin(base, href.strip())
        u, _ = urllib.parse.urldefrag(u)
        p = urllib.parse.urlsplit(u)
        if p.scheme not in ("http", "https"):
            return None
        return urllib.parse.urlunsplit((p.scheme, p.netloc.lower(), p.path or "/", p.query, ""))
    except ValueError:
        return None


def host(u):
    return urllib.parse.urlsplit(u).netloc.lower().removeprefix("www.")


def same(u):
    """/about, /about/ and /about?utm_source=x are one page, so it's only visited once"""
    p = urllib.parse.urlsplit(u)
    q = [(k, v) for k, v in urllib.parse.parse_qsl(p.query, keep_blank_values=True) if not re.fullmatch(r"utm_\w+|fbclid|gclid|msclkid|mc_[ce]id", k, re.I)]
    return host(u) + re.sub(r"/(index\.html?)?$", "", p.path, flags=re.I) + "?" + urllib.parse.urlencode(q)


# ---------- one job ----------
def due(job, st, today, force):
    if force:
        return True
    if not job.get("enabled", True) or st.get("status") == "stopped":
        return False
    last = st.get("last_run")
    last_d = dt.datetime.fromisoformat(last).astimezone(TZ).date() if last else None
    if last_d == today.date():
        return False
    f = job.get("frequency", "daily")
    if f == "daily":
        return True
    if f == "weekly":
        return DAYS[today.weekday()] == str(job.get("day", "mon")).lower()[:3]
    if f == "custom":
        n = max(1, int(job.get("every_days", 3)))
        return last_d is None or (today.date() - last_d).days >= n
    return False


def crawl(job, st, deadline):
    """Returns the pages read, plus the block that ended the run early if there was one."""
    start = norm(job["url"], job["url"])
    site = host(start)
    origin = "{0.scheme}://{0.netloc}".format(urllib.parse.urlsplit(start))
    max_pages = max(1, min(int(job.get("max_pages", 50)), 2000))
    wmin, wmax = float(job.get("wait_min", 6)), float(job.get("wait_max", 12))
    slow = float(st.get("slow", 1))
    path = job.get("path") or ""
    robots_on = job.get("follow_robots", True)

    rp, delay = None, 0
    if robots_on:
        rp = urllib.robotparser.RobotFileParser(origin + "/robots.txt")
        try:
            code, _, body, _ = fetch(origin + "/robots.txt")
            rp.parse(body.splitlines() if code == 200 else [])
            delay = rp.crawl_delay(UA) or rp.crawl_delay("*") or 0
        except Blocked:
            raise
        except Exception:
            rp.parse([])

    def pause():
        if DRY:
            return time.sleep(0.2)
        time.sleep(max(float(delay), random.uniform(wmin, max(wmin, wmax)) * slow))

    def wanted(u):
        if not u or host(u) != site or SKIP_EXT.search(urllib.parse.urlsplit(u).path):
            return False
        if path and not urllib.parse.urlsplit(u).path.startswith(path):
            return False
        return True

    seen, queue, robots_skipped = set(), [], 0
    private = {u for u, n in st.get("refused", {}).items() if n >= 2}

    def add(u):
        nonlocal robots_skipped
        if not wanted(u) or same(u) in seen:
            return
        seen.add(same(u))
        if u in private:
            return
        if rp and not rp.can_fetch(UA, u):
            robots_skipped += 1
            return
        queue.append(u)

    add(start)
    if job.get("use_sitemap", True):
        maps = (rp.site_maps() if rp and rp.site_maps() else None) or [origin + "/sitemap.xml"]
        maps, done_maps = list(maps)[:3], 0
        while maps and done_maps < 6 and len(queue) < max_pages * 3:
            sm = maps.pop(0)
            done_maps += 1
            pause()
            try:
                code, _, body, _ = fetch(sm)
            except Blocked:
                raise
            except Exception:
                continue
            if code != 200:
                continue
            for loc in re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", body):
                loc = html.unescape(loc)
                if re.search(r"\.xml(\.gz)?$", loc, re.I):
                    if host(loc) == site and len(maps) < 6:
                        maps.append(loc)
                else:
                    add(norm(loc, sm))

    # pages refused last time go last, so if they're refused again everything else has been read
    queue.sort(key=lambda u: u in st.get("refused", {}))
    results, failed, gone, n = {}, 0, [], 0
    while queue and len(results) < max_pages and time.time() < deadline:
        u = queue.pop(0)
        if n:
            if n % 50 == 0:
                time.sleep(1 if DRY else 120 * slow)
            else:
                pause()
        n += 1
        try:
            code, ctype, body, final = fetch(u)
        except Blocked as e:
            return results, gone, failed, robots_skipped, (u, str(e))
        except Exception as e:
            print(f"  skip {u}: {e}")
            failed += 1
            continue
        if code in (404, 410):
            gone.append(u)
            continue
        if code != 200 or "html" not in ctype.lower():
            failed += 1
            continue
        p = Page()
        try:
            p.feed(body)
        except Exception:
            pass
        text = p.text()
        if len(text) < 2500 and BLOCK_RX.search(text):
            return results, gone, failed, robots_skipped, (u, "The site showed a block page")
        results[u] = {"title": html.unescape(p.title.strip()) or u, "text": text[:MAX_TEXT]}
        print(f"  {len(results):>4} {u}")
        if job.get("follow_links", True):
            for h in p.links:
                add(norm(h, final or u))
    return results, gone, failed, robots_skipped, None


def run_job(job, state, deadline):
    jid = job["id"]
    st = state.setdefault(jid, {"slow": 1, "blocks": 0})
    folder = os.path.join(DATA, jid)
    old = {p["url"]: p for p in load(os.path.join(folder, "pages.json"), [])}
    stamp = now().isoformat(timespec="seconds")
    print(f"== {jid}: {job['url']} (slowness x{st.get('slow', 1)})")
    try:
        results, gone_urls, failed, robots_skipped, block = crawl(job, st, deadline)
    except Blocked as e:  # robots.txt or the sitemap
        results, gone_urls, failed, robots_skipped, block = {}, [], 0, 0, ("", str(e))
    if block:
        url, why = block
        if url:
            st.setdefault("refused", {})[url] = st.get("refused", {}).get(url, 0) + 1
        st["blocks"] = st.get("blocks", 0) + 1
        st["slow"] = round(st.get("slow", 1) * 1.5, 2)
        st["last_run"] = stamp
        if st["blocks"] >= MAX_BLOCKS:
            st["status"] = "stopped"
            st["message"] = f"Blocked {st['blocks']} times in a row, so this job has stopped for good. Last block: {why}"
        else:
            st["status"] = "blocked"
            st["message"] = f"The site declined a request ({why}). {len(results)} pages were read first. The next run goes 50% slower (block {st['blocks']} of {MAX_BLOCKS})."
        print("  " + st["message"])
        if not results:
            return
    new, changed, gone = [], [], []
    pages = dict(old)
    for u, r in results.items():
        h = hashlib.sha1(r["text"].encode()).hexdigest()
        words = len(r["text"].split())
        prev = old.get(u)
        if not prev:
            new.append(u)
            pages[u] = {"url": u, "title": r["title"], "words": words, "hash": h, "text": r["text"], "first_seen": stamp, "last_changed": stamp, "last_seen": stamp}
        else:
            if prev.get("hash") != h:
                changed.append(u)
                prev.update(title=r["title"], words=words, hash=h, text=r["text"], last_changed=stamp)
            prev["last_seen"] = stamp
            prev.pop("gone", None)
    for u in gone_urls:
        if u in pages and not pages[u].get("gone"):
            pages[u]["gone"] = stamp
            gone.append(u)
    first = not old
    ordered = sorted(pages.values(), key=lambda p: p["url"])
    save(os.path.join(folder, "pages.json"), ordered)
    summary = {"run_at": stamp, "pages_read": len(results), "new": [] if first else new, "changed": changed, "gone": gone,
               "first_run": first, "failed": failed, "robots_skipped": robots_skipped}
    save(os.path.join(folder, "changes.json"), summary)
    hist = load(os.path.join(folder, "history.json"), [])
    hist.insert(0, {k: (len(v) if isinstance(v, list) else v) for k, v in summary.items()})
    save(os.path.join(folder, "history.json"), hist[:90])
    with open(os.path.join(folder, "latest.md"), "w", encoding="utf-8") as f:
        f.write(f"# Spidy scrape: {job.get('name') or job['url']}\n\nRun {stamp}, {len(ordered)} pages\n\n")
        for p in ordered:
            if not p.get("gone"):
                f.write(f"---\n\n## {p['title']}\n\n{p['url']}\n\n{p['text']}\n\n")
    if block:
        return
    st.update(last_run=stamp, status="ok", blocks=0,
              message=("First run: " + str(len(results)) + " pages saved.") if first else
              f"{len(new)} new, {len(changed)} changed, {len(gone)} gone.")
    print("  " + st["message"])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--job", default="", help="run this job id now, whatever its schedule")
    ap.add_argument("--all", action="store_true", help="run every enabled job now")
    a = ap.parse_args()
    jobs = load(os.path.join(ROOT, "schedules.json"), {"jobs": []}).get("jobs", [])
    for j in jobs:
        j["id"] = slug(j.get("id") or j.get("name") or host(j["url"]))
    state = load(os.path.join(DATA, "state.json"), {})
    deadline = time.time() + RUN_BUDGET
    today = now()
    for j in jobs:
        force = a.all or (a.job and a.job == j["id"])
        if a.job and not force:
            continue
        if time.time() > deadline:
            break
        if due(j, state.get(j["id"], {}), today, force):
            run_job(j, state, deadline)
            save(os.path.join(DATA, "state.json"), state)
    # index for the page
    index = []
    for j in jobs:
        st = state.get(j["id"], {})
        ch = load(os.path.join(DATA, j["id"], "changes.json"), {})
        index.append({"id": j["id"], "name": j.get("name") or host(j["url"]), "url": j["url"],
                      "frequency": j.get("frequency", "daily"), "day": j.get("day"), "every_days": j.get("every_days"),
                      "enabled": j.get("enabled", True), "last_run": st.get("last_run"), "status": st.get("status", "waiting for first run"),
                      "message": st.get("message", ""), "slow": st.get("slow", 1),
                      "counts": {k: len(ch.get(k, [])) for k in ("new", "changed", "gone")}, "pages_read": ch.get("pages_read", 0)})
    # only written when something's different, so a night with nothing due doesn't make a commit
    path = os.path.join(DATA, "index.json")
    if load(path, {}).get("jobs") != index:
        save(path, {"updated": now().isoformat(timespec="seconds"), "jobs": index})


if __name__ == "__main__":
    sys.exit(main())
