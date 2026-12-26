import hashlib
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.request import Request, urlopen
from urllib.error import HTTPError

from board import serve
from guardian import Guardian, Feed

ROWS = json.loads(Path(__file__).with_name("board.json").read_text())


class Tests(unittest.TestCase):
    def watch(self, *args, **kwargs):
        engine = Guardian(*args, **kwargs)
        self.addCleanup(engine.close)
        return engine

    def test_demo(self):
        watch = self.watch()
        states = [watch.apply(row) for row in ROWS]
        self.assertEqual([r["decision"] for r in states],
                         ["start", "risk", "repeat", "update", "stale", "recovery"])
        self.assertEqual([r["margin"] for r in states], [17, -6, -6, -11, -11, 9])
        self.assertEqual([r["notice"] for r in states if r["notice"]], ["risk", "recovery"])
        self.assertEqual(states[1]["shift_arrival"], 23)
        self.assertEqual(states[3]["shift_close"], -5)
        self.assertEqual(states[4]["close"], ROWS[3]["close"])
        self.assertEqual(states[5]["shift_close"], 20)

    def test_midnight_different_offsets(self):
        result = self.watch().apply(dict(ROWS[0], arrival="2026-12-31T05:52:00Z",
                                         close="2026-12-31T00:15:00-06:00"))
        self.assertEqual(result["target"], "2026-12-30T23:52:00-06:00")
        self.assertEqual((result["margin"], result["notice"]), (0, None))

    def test_less_than_one_minute_short(self):
        row = dict(ROWS[0], arrival="2026-12-30T17:37:01-06:00")
        state = self.watch().apply(row)
        self.assertEqual((state["margin"], state["notice"]), (-1, "risk"))

    def test_personal_pace_changes_outcome(self):
        self.assertEqual(self.watch(walk=10).apply(ROWS[1])["margin"], 2)
        self.assertEqual(self.watch(walk=30).apply(ROWS[1])["margin"], -18)
        self.assertRaises(ValueError, Guardian, walk=0)
        self.assertRaises(ValueError, Guardian, reserve=-2)

    def test_already_closed(self):
        value = self.watch().apply(dict(ROWS[0], close="2026-12-30T17:00:00-06:00"))
        self.assertEqual((value["margin"], value["notice"]), (-43, "risk"))

    def test_bad_snapshot_cannot_create_a_recovery(self):
        watch = self.watch()
        watch.apply(ROWS[1])
        bad = [None, {}, dict(ROWS[5], trip="other trip"), dict(ROWS[5], rev=True),
               dict(ROWS[5], close=None), dict(ROWS[5], arrival="2026-12-30T17:43"),
               dict(ROWS[5], rev=2), dict(ROWS[5], rev=10**40)]
        for row in bad:
            with self.subTest(row=row):
                self.assertRaises(ValueError, watch.apply, row)
        self.assertEqual(watch.apply(ROWS[3])["recoveries"], 0)
        self.assertEqual(watch.apply(ROWS[5])["notice"], "recovery")

    def test_same_snapshot_new_revision_and_new_risk(self):
        watch = self.watch()
        watch.apply(ROWS[1])
        self.assertIsNone(watch.apply(dict(ROWS[1], rev=3))["notice"])
        watch.apply(ROWS[5])
        self.assertEqual(watch.apply(dict(ROWS[1], rev=5))["risks"], 2)

    def test_restart_two_readers_and_wrong_profile(self):
        with tempfile.TemporaryDirectory() as folder:
            db = str(Path(folder) / "trip.sqlite")
            watch = self.watch(db)
            other = self.watch(db)
            watch.apply(ROWS[0])
            self.assertEqual(other.apply(ROWS[1])["notice"], "risk")
            self.assertIsNone(watch.apply(ROWS[1])["notice"])
            watch.close()
            other.close()
            self.assertRaises(ValueError, Guardian, db, walk=8)
            reopened = self.watch(db)
            self.assertEqual(reopened.apply(ROWS[1])["decision"], "repeat")
            final = reopened.apply(ROWS[-1])
            self.assertEqual((final["risks"], final["recoveries"]), (1, 1))

    @patch("guardian.subprocess.run")
    def test_reject_untrusted_discovery(self, cmd):
        for url in ("http://sprite.internal.evil.test/a", "https://example.org",
                    "http://sprite.internal/v1/gateway/custom_api/../../other"):
            cmd.return_value.stdout = json.dumps({"match": "connected", "connector": {
                "gateway_base_url": url, "provider": "custom_api"}})
            self.assertRaises(ValueError, Feed)
        cmd.return_value.stdout = '{"match":"restricted"}'
        self.assertRaises(ValueError, Feed)

    def test_board_read_scope(self):
        import secrets
        key = secrets.token_urlsafe(32)
        http = serve(ROWS, hashlib.sha256(key.encode()).digest(), port=0)
        self.addCleanup(http.server_close)
        threading.Thread(target=http.serve_forever, daemon=True).start()
        self.addCleanup(http.shutdown)
        root = f"http://127.0.0.1:{http.server_port}"
        headers = {"Authorization": "Bearer " + key}
        with urlopen(Request(root + "/updates/1", headers=headers), timeout=3) as response:
            self.assertEqual(json.load(response), ROWS[1])
        for route, auth, status in [("/updates/0", {}, 401), ("/updates/100", headers, 404),
                                    ("/other", headers, 404)]:
            with self.assertRaises(HTTPError) as error:
                urlopen(Request(root + route, headers=auth), timeout=3)
            self.assertEqual(error.exception.code, status)
            error.exception.close()


if __name__ == "__main__":
    unittest.main()
