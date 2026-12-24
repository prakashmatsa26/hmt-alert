#!/usr/bin/env python3
"""Alert when a watch on hmtwatches.in becomes buyable. Standard library only.

  python3 hmt_alert.py --test            send a test notification and show what it detects
  python3 hmt_alert.py                   check once (for GitHub Actions)
  python3 hmt_alert.py --loop 120        check every 120 seconds (own computer / phone)
"""
import json, os, re, sys, time, urllib.request
from concurrent.futures import ThreadPoolExecutor
from html.parser import HTMLParser
from urllib.parse import urljoin

BASE = os.environ.get("HMT_BASE", "https://www.hmtwatches.in/")
TOPIC = os.environ.get("NTFY_TOPIC", "")
STATE = "state.json"
LIST_PAGES = ["", "cooming_soon", "hmt_premium_watches"]   # site's own spelling
BLOCKERS = ("out of stock", "sold out", "coming soon", "notify me")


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
    with urllib.request.urlopen(req, timeout=30) as r:
        page = Page()
        page.feed(r.read().decode("utf-8", "replace"))
    return page


def status(url):
    """'available', 'unavailable', or None if the page could not be judged."""
    try:
        text = " ".join(" ".join(fetch(url).text).lower().split())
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
    found = set()
    for path in LIST_PAGES:
        try:
            found |= fetch(urljoin(BASE, path)).links
        except Exception as e:
            print("could not read list page", path or "home", e)
    return found


def check():
    try:
        with open(STATE) as f:
            state = json.load(f)
    except FileNotFoundError:
        state = {"watches": {}, "broken": False}
    first_run = not state["watches"]
    found = discover()
    urls = sorted(found | set(state["watches"]))   # keep watching ones that leave the homepage
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = dict(zip(urls, pool.map(status, urls)))

    # Never fail silently: say so once if the site can't be read.
    broken = not found or not any(results.values())
    if broken:
        if not state["broken"] and notify("HMT checker needs attention",
                                          "It can't read the site. Check the logs."):
            state["broken"] = True
    else:
        state["broken"] = False

    for url, now in results.items():
        if now is None:
            continue
        newly = now == "available" and state["watches"].get(url) != "available"
        if newly and not first_run:
            if not notify("HMT available now", name_of(url), url):
                continue                            # try again next round
        state["watches"][url] = now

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
        for u in links:
            print(status(u), u)
    elif "--loop" in sys.argv:
        i = sys.argv.index("--loop")
        every = max(60, int(sys.argv[i + 1])) if len(sys.argv) > i + 1 else 120
        while True:
            try:
                check()
            except Exception as e:
                print("check failed:", e)
            time.sleep(every)
    else:
        check()
