"""Florida -> Bangkok business-class fare tracker (free, Google Flights via fast-flights).

Run: python tracker.py           (full scan, save, alert, publish)
     python tracker.py --no-push (skip GitHub publish)
"""
import json
import random
import subprocess
import sys
import time
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path

import bonuses
from fast_flights import FlightQuery, Passengers, create_query, get_flights

ROOT = Path(__file__).resolve().parent
CFG = json.loads((ROOT / "config.json").read_text())
APP = ROOT / "docs"            # GitHub Pages folder (the phone app)
DATA = APP / "data.json"       # history + latest scan, read by the app
LOG = ROOT / "tracker.log"
NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)  # no console flashes when run hidden


def log(msg):
    line = f"{datetime.now():%Y-%m-%d %H:%M:%S} {msg}"
    if sys.stdout:
        print(line)
    with LOG.open("a", encoding="utf-8") as f:
        f.write(line + "\n")


def search_dates():
    d = date.fromisoformat(CFG["depart_from"])
    end = date.fromisoformat(CFG["depart_to"])
    while d <= end:
        if d >= date.today() + timedelta(days=1):
            for length in CFG["trip_lengths_days"]:
                yield d, d + timedelta(days=length)
        d += timedelta(days=CFG["date_step_days"])


def search(origin, dep, ret):
    legs = [FlightQuery(date=dep.isoformat(), from_airport=origin, to_airport=CFG["destination"])]
    if CFG["trip"] == "round-trip":
        legs.append(FlightQuery(date=ret.isoformat(), from_airport=CFG["destination"], to_airport=origin))
    q = create_query(flights=legs, seat=CFG["seat"], trip=CFG["trip"],
                     passengers=Passengers(adults=CFG["adults"]), language="en-US", currency="USD")
    results = [f for f in get_flights(q) if f.price and f.price > 0]
    if not results:
        return None
    best = min(results, key=lambda f: f.price)
    mins = sum(s.duration for s in best.flights)
    return {
        "origin": origin, "depart": dep.isoformat(), "return": ret.isoformat(),
        "price": best.price, "airlines": sorted(set(best.airlines)),
        "stops": max(len(best.flights) - 1, 0), "flight_minutes": mins,
        "url": q.url(),
    }


def notify(title, body, url=None, priority="high"):
    topic = CFG.get("ntfy_topic")
    if not topic:
        return
    headers = {"Title": title, "Priority": priority, "Tags": "airplane"}
    if url:
        headers["Click"] = url
    req = urllib.request.Request(f"https://ntfy.sh/{topic}", data=body.encode("utf-8"),
                                 headers=headers, method="POST")
    try:
        urllib.request.urlopen(req, timeout=20)
        log(f"alert sent: {title}")
    except Exception as e:
        log(f"alert failed: {e}")


def publish():
    try:
        subprocess.run(["git", "add", "docs/data.json", "docs/bonuses.json"], cwd=ROOT, check=True, creationflags=NOWIN)
        r = subprocess.run(["git", "diff", "--cached", "--quiet"], cwd=ROOT, creationflags=NOWIN)
        if r.returncode == 0:
            return
        subprocess.run(["git", "commit", "-m", f"scan {datetime.now():%Y-%m-%d %H:%M}"], cwd=ROOT,
                       check=True, capture_output=True, creationflags=NOWIN)
        subprocess.run(["git", "push", "-q"], cwd=ROOT, check=True, capture_output=True, creationflags=NOWIN)
        log("published to phone app")
    except Exception as e:
        log(f"publish failed: {e}")


def main():
    push = CFG.get("publish_to_github") and "--no-push" not in sys.argv
    data = json.loads(DATA.read_text()) if DATA.exists() else {"runs": [], "best_ever": None}
    prev_best = (data.get("best_ever") or {}).get("price")
    bonuses.check(notify, log)

    fares, failed = [], 0
    for origin in CFG["origins"]:
        for dep, ret in search_dates():
            try:
                r = search(origin, dep, ret)
                if r:
                    fares.append(r)
                    log(f"{origin} {dep} -> {ret}: ${r['price']:,}")
            except Exception as e:
                failed += 1
                log(f"{origin} {dep}: error {e!r}"[:300])
            time.sleep(random.uniform(*CFG["delay_seconds"]))

    if not fares:
        log(f"scan got no fares ({failed} errors)")
        if push:
            publish()  # still ship any bonus update
        if failed:
            notify("Flight tracker problem", f"Scan got 0 fares, {failed} errors. Google may be blocking.",
                   priority="default")
        return

    fares.sort(key=lambda f: f["price"])
    cheapest = fares[0]
    now = datetime.now().isoformat(timespec="minutes")
    run = {"time": now, "cheapest": cheapest["price"],
           "by_origin": {o: min((f["price"] for f in fares if f["origin"] == o), default=None)
                         for o in CFG["origins"]},
           "searched": len(fares), "errors": failed}
    data["runs"] = (data.get("runs", []) + [run])[-400:]
    data["latest"] = {"time": now, "fares": fares}
    data["config"] = {k: CFG[k] for k in ("origins", "destination", "seat", "trip", "adults",
                                          "depart_from", "depart_to", "trip_lengths_days", "target_price")}
    new_low = prev_best is None or cheapest["price"] < prev_best
    if new_low:
        data["best_ever"] = {**cheapest, "found": now}
    APP.mkdir(exist_ok=True)
    DATA.write_text(json.dumps(data, indent=1))
    log(f"scan done: cheapest ${cheapest['price']:,} {cheapest['origin']} {cheapest['depart']} "
        f"({len(fares)} fares, {failed} errors)")

    # Alerts: under target, or a real new low (ignore the very first run's baseline)
    msg = (f"${cheapest['price']:,} {cheapest['origin']}->BKK business, "
           f"{cheapest['depart']} to {cheapest['return']}, {', '.join(cheapest['airlines'])}, "
           f"{cheapest['stops']} stop(s)")
    if cheapest["price"] <= CFG["target_price"]:
        notify(f"DEAL under ${CFG['target_price']:,}!", msg, cheapest["url"], priority="urgent")
    elif prev_best is not None and new_low and prev_best - cheapest["price"] >= CFG["alert_on_new_low_drop"]:
        notify(f"New low: ${cheapest['price']:,} (was ${prev_best:,})", msg, cheapest["url"])

    if push:
        publish()


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        log(f"CRASH: {e!r}")
        raise
