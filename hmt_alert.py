#!/usr/bin/env python3
"""Alert when a men's watch on hmtwatches.in/mens becomes buyable. Standard library only.

  python3 hmt_alert.py --test            send a test notification and show what it detects
  python3 hmt_alert.py                   check once (for GitHub Actions)
  python3 hmt_alert.py --loop 120        check every 120 seconds (own computer / phone)
"""
import json, os, random, re, sys, time, urllib.request
from urllib.error import HTTPError
from http.cookiejar import CookieJar
from html.parser import HTMLParser
from urllib.parse import unquote, urlencode, urljoin

BASE = os.environ.get("HMT_BASE", "https://www.hmtwatches.in/")
TOPIC = os.environ.get("NTFY_TOPIC", "")
STATE = "state.json"
BLOCKERS = ("out of stock", "sold out", "coming soon", "notify me")


GAP = float(os.environ.get("HMT_GAP", "2"))        # seconds between requests
WAIT = float(os.environ.get("HMT_WAIT", "60"))     # first pause after "Too Many Requests"


class Blocked(Exception):
    pass


def politely(open_it, req):
    """One request at a time, slowly. Pause and retry if the site says we are too fast."""
    for attempt in range(3):
        time.sleep(GAP)
        try:
            return open_it(req, timeout=30)
        except HTTPError as e:
            if e.code != 429:
                raise
            asked = e.headers.get("Retry-After", "")
            pause = min(int(asked), 900) if asked.isdigit() else WAIT * (attempt + 1)
            if attempt < 2:
                print(f"site says slow down, waiting {pause:.0f}s")
                time.sleep(pause)
    raise Blocked("HTTP 429: Too Many Requests")


class Page(HTMLParser):
    """Collects visible text and product links."""
    def __init__(self):
        super().__init__()
        self.text, self.links, self.skip = [], set(), 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.skip += 1
        href = dict(attrs).get("href") or ""
        if re.search(r"(^|/)product-\d+-", href):
            self.links.add(urljoin(BASE, href.strip()))

    def handle_endtag(self, tag):
        if tag in ("script", "style") and self.skip:
            self.skip -= 1

    def handle_data(self, data):
        if not self.skip:
            self.text.append(data)


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (personal stock alert)"})
    with politely(urllib.request.urlopen, req) as r:
        page = Page()
        page.feed(r.read().decode("utf-8", "replace"))
    return page


def status(url):
    """'available', 'unavailable', or None if the page could not be judged."""
    try:
        text = " ".join(" ".join(fetch(url).text).lower().split())
    except Blocked:
        raise
    except Exception as e:
        print("could not read", url, e)
        return None
    if any(word in text for word in BLOCKERS):
        return "unavailable"
    return "available" if "add to cart" in text else None


def notify(title, message, link=BASE):
    print(title, "|", message, "|", link)
    if not TOPIC:
        print("NTFY_TOPIC is not set, so nothing was sent")
        return False
    req = urllib.request.Request(
        "https://ntfy.sh/" + TOPIC, data=message.encode("utf-8"),
        headers={"Title": title, "Priority": "urgent", "Tags": "watch", "Click": link})
    try:
        urllib.request.urlopen(req, timeout=30).close()
        return True
    except Exception as e:
        print("notification failed:", e)
        return False


def name_of(url):
    return re.sub(r".*/product-\d+-", "", url).replace("-", " ").upper()


def discover():
    """The men's list, requested the same way hmtwatches.in/mens does it in a browser."""
    jar = CookieJar()
    web = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    web.addheaders = [("User-Agent", "Mozilla/5.0 (personal stock alert)")]
    mens = urljoin(BASE, "mens")
    found = set()
    try:
        politely(web.open, mens).read()
        politely(web.open, urljoin(BASE, "hmt-hello")).read()   # sets the session cookies
        token = next((unquote(c.value) for c in jar if c.name == "XSRF-TOKEN"), "")
        for count in range(1, 51):                                # each step is one "Load more"
            body = urlencode({"load_more_count": count, "menu_val": "", "gender_type": 1}).encode()
            req = urllib.request.Request(urljoin(BASE, "filter_products"), data=body, headers={
                "X-XSRF-TOKEN": token, "X-Requested-With": "XMLHttpRequest", "Referer": mens})
            with politely(web.open, req) as r:
                html = json.load(r)["html"]
            page = Page()
            page.feed(html)
            if not page.links - found:
                break
            found |= page.links
    except Exception as e:
        print("could not read the men's list:", e)
        return set()          # a partial list would cause false alerts later
    return found


def check():
    try:
        with open(STATE) as f:
            state = json.load(f)
    except FileNotFoundError:
        state = {}
    if state.get("scope") != "mens":
        state = {"scope": "mens", "watches": {}, "broken": False}
    first_run = not state["watches"]
    found = discover()
    if found:                                      # gone from the list = not buyable any more
        for u in set(state["watches"]) - found:
            state["watches"][u] = "unavailable"

    # Brand-new listings first, then the rest in random order.
    urls = sorted(found, key=lambda u: (u in state["watches"], random.random()))
    readable = 0
    for url in urls:
        try:
            now = status(url)
        except Blocked as e:
            print(e, "- stopping this round, will try again next time")
            break
        if now is None:
            continue
        readable += 1
        newly = now == "available" and state["watches"].get(url) != "available"
        if newly and not first_run:
            if not notify("HMT available now", name_of(url), url):
                continue                            # try again next round
        state["watches"][url] = now

    # Never fail silently: say so once if the site can't be read.
    if not found or not readable:
        if not state["broken"] and notify("HMT checker needs attention",
                                          "It can't read the site. Check the logs."):
            state["broken"] = True
    else:
        state["broken"] = False

    if first_run and state["watches"]:
        live = [u for u, s in state["watches"].items() if s == "available"]
        notify("HMT checker is running",
               f"Tracking {len(state['watches'])} watches, {len(live)} buyable right now.")

    with open(STATE, "w") as f:
        json.dump(state, f, indent=1, sort_keys=True)
    print(f"checked {len(urls)} watches")


if __name__ == "__main__":
    if "--test" in sys.argv:
        notify("HMT test", "Notifications work.")
        links = sorted(discover())
        print(len(links), "watches found")
        print("showing 5 of them:")
        for u in links[:5]:
            try:
                print(status(u), u)
            except Blocked as e:
                print(e)
                break
    elif "--loop" in sys.argv:
        i = sys.argv.index("--loop")
        every = max(60, int(sys.argv[i + 1])) if len(sys.argv) > i + 1 else 120
        while True:
            started = time.time()
            try:
                check()
            except Exception as e:
                print("check failed:", e)
            time.sleep(max(60, every - (time.time() - started)))
    else:
        check()
