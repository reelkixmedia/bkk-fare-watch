"""Transfer-bonus watcher for Chase, Amex and Marriott points.

Reads Frequent Miler's free "current point transfer bonuses" table, keeps the ones
from Nikko's cards, writes docs/bonuses.json for the app, and alerts on new ones.
"""
import json
import re
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

from selectolax.lexbor import LexborHTMLParser

SOURCE = "https://frequentmiler.com/current-point-transfer-bonuses/"
OUT = Path(__file__).resolve().parent / "docs" / "bonuses.json"
CHECK_EVERY = timedelta(hours=6)

CARDS = {"Chase Ultimate Rewards": "chase", "Amex Membership Rewards": "amex", "Marriott Bonvoy": "marriott"}
# Transfer partner name (as Frequent Miler writes it) -> program key used in points.json
PROGRAMS = [
    ("Aeroplan", "aeroplan"), ("LifeMiles", "lifemiles"), ("American", "aa"),
    ("Qatar", "qatar"), ("British Airways", "qatar"),  # BA Avios move 1:1 to Qatar
    ("ANA", "ana"), ("Singapore", "singapore"), ("United", "united"),
    ("Cathay", "cathay"), ("Alaska", "alaska"), ("Atmos", "alaska"),
]


def _date(cell):
    m = re.search(r"(\d{2})/(\d{2})/(\d{2})$", cell)
    return f"20{m.group(3)}-{m.group(1)}-{m.group(2)}" if m else None


def fetch():
    req = urllib.request.Request(SOURCE, headers={
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                      "(KHTML, like Gecko) Chrome/140.0 Safari/537.36"})
    html = urllib.request.urlopen(req, timeout=30).read().decode("utf-8", "ignore")
    table = LexborHTMLParser(html).css_first("table")  # first table = current bonuses
    if table is None:
        raise ValueError("bonus table not found")
    found = []
    for row in table.css("tr")[1:]:
        cells = [c.text(strip=True) for c in row.css("td")]
        if len(cells) < 5 or cells[0] not in CARDS:
            continue
        pct = re.search(r"(\d+)%", cells[2])
        prog = next((key for name, key in PROGRAMS if name.lower() in cells[1].lower()), None)
        found.append({
            "card": CARDS[cells[0]], "to": cells[1], "program": prog,
            "pct": int(pct.group(1)) if pct else None, "up_to": "up to" in cells[2].lower(),
            "details": cells[2], "start": _date(cells[3]), "end": _date(cells[4]),
        })
    return found


def check(notify, log, force=False):
    """Refresh bonuses at most every 6 h. Returns True if bonuses.json changed."""
    old = json.loads(OUT.read_text()) if OUT.exists() else {}
    last = old.get("checked")
    if not force and last and datetime.now() - datetime.fromisoformat(last) < CHECK_EVERY:
        return False
    try:
        bonuses = fetch()
    except Exception as e:
        log(f"bonus check failed: {e!r}"[:300])
        return False
    seen = set(old.get("seen", []))
    first_run = not old
    for b in bonuses:
        bid = f"{b['card']}|{b['to']}|{b['start']}"
        if bid in seen:
            continue
        seen.add(bid)
        if first_run:
            continue  # don't blast alerts for bonuses that were already running
        card = {"chase": "Chase", "amex": "Amex", "marriott": "Marriott"}[b["card"]]
        useful = b["program"] is not None
        end = datetime.fromisoformat(b["end"]).strftime("%b %d").replace(" 0", " ") if b["end"] else "?"
        notify(f"{'Bangkok-useful ' if useful else ''}transfer bonus: {card} to {b['to']}",
               f"{b['details']}. Ends {end}.", SOURCE, priority="high" if useful else "default")
    if first_run:
        useful = [b for b in bonuses if b["program"]]
        if useful:
            notify("Transfer bonuses running now (Bangkok-useful)",
                   "\n".join(f"{b['details']} (ends {b['end']})" for b in useful), SOURCE)
    OUT.write_text(json.dumps({
        "checked": datetime.now().isoformat(timespec="minutes"),
        "source": SOURCE, "active": bonuses, "seen": sorted(seen)[-300:],
    }, indent=1))
    log(f"bonus check: {len(bonuses)} active from your cards")
    return True
