"""Connection Guardian. Run the decision loop on a Fly.io Sprite."""
import argparse
from datetime import datetime, timedelta, timezone
import json
import math
from pathlib import Path
import re
import sqlite3
import subprocess
import time
from urllib.request import build_opener, HTTPRedirectHandler, ProxyHandler

TRIP = "FG482-ORD-FG216-20261230"
PAGES = 6


def instant(value):
    if not isinstance(value, str):
        raise ValueError("Missing timestamp")
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.utcoffset() is None:
        raise ValueError("UTC offset required")
    return dt


def minutes(value):
    return math.floor(value.total_seconds() / 60)


class Guardian:
    """One trip and set of personal preferences per durable watch."""
    def __init__(self, filename=":memory:", walk=18, reserve=5, trip=TRIP):
        if any(type(n) is not int or n < 0 or n > 360 for n in (walk, reserve)) or walk == 0:
            raise ValueError("Check walk and reserve")
        self.trip, self.walk, self.reserve = trip, walk, reserve
        self.db = sqlite3.connect(filename)
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS watch(
            id INTEGER PRIMARY KEY CHECK(id=1), trip TEXT, walk INTEGER, reserve INTEGER,
            rev INTEGER, arrival TEXT, deadline TEXT, margin INTEGER);
        CREATE TABLE IF NOT EXISTS notices(
            rev INTEGER PRIMARY KEY, kind TEXT, margin INTEGER);
        """)
        with self.db:
            self.db.execute("INSERT OR IGNORE INTO watch VALUES (1,?,?,?,0,NULL,NULL,NULL)",
                            (trip, walk, reserve))
        if self.db.execute("SELECT trip,walk,reserve FROM watch").fetchone() != (trip, walk, reserve):
            self.db.close()
            raise ValueError("Use a separate watch file for a new trip or different walk plan")

    def close(self):
        self.db.close()

    def apply(self, event):
        if not isinstance(event, dict) or event.get("trip") != self.trip:
            raise ValueError("Unrelated flight pair")
        rev = event.get("rev")
        if type(rev) is not int or not 1 <= rev < 2**63:
            raise ValueError("Unknown revision")
        a, d = instant(event.get("arrival")), instant(event.get("close"))
        a = a.astimezone(d.tzinfo)
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            old, prev_a, prev_d, margin = self.db.execute(
                "SELECT rev,arrival,deadline,margin FROM watch").fetchone()
            notice = None
            delta_a = delta_d = 0
            if rev <= old:
                saved_a, saved_d = instant(prev_a), instant(prev_d)
                if rev == old and (a, d) != (saved_a, saved_d):
                    raise ValueError("Conflicting revision")
                decision = "repeat" if rev == old else "stale"
                a, d = saved_a, saved_d
            else:
                slack = minutes(d - a) - self.walk - self.reserve
                if old:
                    delta_a = minutes(a - instant(prev_a))
                    delta_d = minutes(d - instant(prev_d))
                if slack < 0 and (margin is None or margin >= 0):
                    notice = "risk"
                elif slack >= 0 and margin is not None and margin < 0:
                    notice = "recovery"
                decision = notice or ("start" if old == 0 else "update")
                if notice:
                    self.db.execute("INSERT INTO notices VALUES (?,?,?)", (rev, notice, slack))
                self.db.execute("UPDATE watch SET rev=?,arrival=?,deadline=?,margin=?",
                                (rev, a.isoformat(), d.isoformat(), slack))
                margin, old = slack, rev
            counts = dict(self.db.execute("SELECT kind,COUNT(*) FROM notices GROUP BY kind"))
            target = d - timedelta(minutes=self.walk + self.reserve)
            return dict(rev=old, received=rev, arrival=a.isoformat(), close=d.isoformat(),
                        target=target.isoformat(), latest_gate=(d-timedelta(minutes=self.reserve)).isoformat(),
                        walk=self.walk, reserve=self.reserve, available=minutes(d - a),
                        margin=margin, decision=decision, notice=notice,
                        shift_arrival=delta_a, shift_close=delta_d,
                        risks=counts.get("risk", 0), recoveries=counts.get("recovery", 0))


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


class Feed:
    def __init__(self):
        result = subprocess.run(["sprite-env", "connectors", "find", "guardian-board"],
                                timeout=10, capture_output=True, check=True, text=True)
        found = json.loads(result.stdout)
        connector = found.get("connector") or {}
        url = connector.get("gateway_base_url", "").rstrip("/")
        if (found.get("match") != "connected" or connector.get("provider") != "custom_api"
                or not re.fullmatch(r"http://sprite\.internal/v1/gateway/custom_api/[a-zA-Z0-9_-]+", url)):
            raise ValueError("No approved gateway")
        self.base = url
        self.http = build_opener(ProxyHandler({}), NoRedirect())

    def read(self, index):
        with self.http.open(f"{self.base}/updates/{index}", timeout=6) as response:
            raw = response.read(4097)
            if response.status != 200 or len(raw) > 4096:
                raise ValueError("Incomplete provider response")
            return json.loads(raw)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", choices=("offline", "sprite"), default="offline")
    parser.add_argument("--db", default=":memory:")
    parser.add_argument("--walk", type=int, default=18)
    parser.add_argument("--reserve", type=int, default=5)
    parser.add_argument("--interval", type=float, default=6)
    args = parser.parse_args()
    if not 0 <= args.interval <= 3600:
        parser.error("Interval must be between 0 and 3600 seconds")
    if args.source == "sprite" and args.interval < 1:
        parser.error("Allow at least one second between provider reads")
    engine = Guardian(args.db, args.walk, args.reserve)
    try:
        if args.source == "offline":
            read = json.loads(Path(__file__).with_name("board.json").read_text()).__getitem__
        else:
            read = Feed().read
        for index in range(PAGES):
            for attempt in range(3):
                try:
                    state = engine.apply(read(index))
                    break
                except (ValueError, OSError, IndexError, OverflowError):
                    if attempt == 2:
                        raise
                    # Never fall back to a fixture or turn an outage into a recovery.
                    time.sleep(2 ** attempt)
            state.update(source=args.source, step=index + 1,
                         checked=datetime.now(timezone.utc).isoformat(timespec="seconds"))
            print(json.dumps(state, separators=(",", ":")), flush=True)
            if index + 1 < PAGES:
                time.sleep(args.interval)
    except (OSError, ValueError, IndexError, OverflowError, subprocess.SubprocessError):
        parser.exit(1, "Feed unavailable or invalid. Last accepted decision retained.\n")
    finally:
        engine.close()


if __name__ == "__main__":
    main()
