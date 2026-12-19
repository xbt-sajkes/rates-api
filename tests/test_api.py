"""Тести: піднімають сервер на випадковому порту з тимчасовими файлами.
Запуск: python3 -m unittest discover tests
НБУ підміняється фейковими функціями, щоб тести не залежали від інтернету."""
import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
TMP = tempfile.mkdtemp()
os.environ["KEYS_FILE"] = os.path.join(TMP, "keys.json")
os.environ["DATA_FILE"] = os.path.join(TMP, "data.json")

import app  # noqa: E402
import auth  # noqa: E402
import nbu  # noqa: E402

FAKE_RATES = {
    "USD": {"code": "USD", "name": "Долар США", "rate": 40.0, "date": "12.12.2026"},
    "EUR": {"code": "EUR", "name": "Євро", "rate": 50.0, "date": "12.12.2026"},
    "PLN": {"code": "PLN", "name": "Злотий", "rate": 10.0, "date": "12.12.2026"},
}
FAKE_PREV = {
    "USD": {"code": "USD", "name": "Долар США", "rate": 39.6, "date": "11.12.2026"},
    "EUR": {"code": "EUR", "name": "Євро", "rate": 50.5, "date": "11.12.2026"},
}


def fake_range(code, start, end):
    return [{"date": f"{d:02d}.12.2026", "rate": 40.0 + d / 10} for d in range(1, 11)]


def boom(*args):
    raise OSError("network is unreachable")


class ApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.key = auth.create_key("test")
        cls.server = app.ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        cls.base = f"http://127.0.0.1:{cls.server.server_port}"
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def setUp(self):
        nbu.reset()
        nbu._fetch = lambda: dict(FAKE_RATES)
        nbu._fetch_date = lambda d: dict(FAKE_PREV)
        nbu._fetch_range = fake_range

    def call(self, method, path, body=None, key="default"):
        key = self.key if key == "default" else key
        headers = {"Content-Type": "application/json"}
        if key:
            headers["X-API-Key"] = key
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    # ---------- службові ----------
    def test_service_endpoints_are_public(self):
        for path in ("/", "/version", "/health"):  # POST /register теж публічний, див. нижче
            status, _ = self.call("GET", path, key=None)
            self.assertEqual(status, 200, path)
        _, v = self.call("GET", "/version", key=None)
        self.assertEqual(v["version"], app.APP_VERSION)
        self.assertIn("git_commit", v)

    def test_at_least_10_main_endpoints(self):
        _, data = self.call("GET", "/", key=None)
        main = [e for e in data["endpoints"] if not e["public"]]
        self.assertGreaterEqual(len(main), 10)

    def test_401_without_or_with_wrong_key(self):
        self.assertEqual(self.call("GET", "/rates", key=None)[0], 401)
        self.assertEqual(self.call("GET", "/rates", key="wrong")[0], 401)
        self.assertEqual(self.call("POST", "/alerts", {"code": "USD"}, key=None)[0], 401)

    # ---------- курси ----------
    def test_rates_with_daily_change(self):
        s, r = self.call("GET", "/rates")
        self.assertEqual((s, r["count"]), (200, 3))
        usd = next(x for x in r["rates"] if x["code"] == "USD")
        self.assertAlmostEqual(usd["change"], 0.4)
        self.assertIsNone(next(x for x in r["rates"] if x["code"] == "PLN")["change"])
        self.assertEqual(r["meta"]["prev_date"], "11.12.2026")
        s, r = self.call("GET", "/rates/usd")
        self.assertEqual((s, r["rate"]), (200, 40.0))
        self.assertEqual(self.call("GET", "/rates/XXX")[0], 404)

    def test_history(self):
        s, h = self.call("GET", "/rates/USD/history?days=30")
        self.assertEqual((s, h["count"]), (200, 10))
        self.assertAlmostEqual(h["stats"]["min"], 40.1)
        self.assertAlmostEqual(h["stats"]["change"], 0.9)
        self.assertEqual(self.call("GET", "/rates/USD/history?days=3")[0], 400)
        self.assertEqual(self.call("GET", "/rates/USD/history?days=abc")[0], 400)

    def test_convert(self):
        s, c = self.call("GET", "/convert?from=USD&to=EUR&amount=100")
        self.assertEqual((s, c["result"]), (200, 80.0))
        self.assertEqual(self.call("GET", "/convert?from=USD&amount=-1")[0], 400)

    # ---------- обрані ----------
    def test_favorites(self):
        _, f = self.call("GET", "/favorites")
        before = f["count"]
        self.call("DELETE", "/favorites/PLN")
        self.assertEqual(self.call("POST", "/favorites", {"code": "pln"})[0], 201)
        self.assertEqual(self.call("POST", "/favorites", {"code": "PLN"})[0], 409)
        self.assertEqual(self.call("POST", "/favorites", {"code": "XYZ"})[0], 404)
        self.assertEqual(self.call("POST", "/favorites", {"code": "1"})[0], 400)
        _, f = self.call("GET", "/favorites")
        self.assertEqual(f["count"], max(before, f["count"]))
        self.assertEqual(self.call("DELETE", "/favorites/PLN")[0], 200)
        self.assertEqual(self.call("DELETE", "/favorites/PLN")[0], 404)

    # ---------- сповіщення про курс (CRUD) ----------
    def test_alerts_crud(self):
        s, a = self.call("POST", "/alerts", {"code": "USD", "condition": "above",
                                             "target": 41, "comment": "продати"})
        self.assertEqual((s, a["reached"]), (201, False))
        aid = a["id"]
        self.assertEqual(self.call("GET", f"/alerts/{aid}")[1]["comment"], "продати")
        s, a = self.call("PUT", f"/alerts/{aid}", {"target": 39.5})
        self.assertEqual((s, a["target"], a["reached"]), (200, 39.5, True))
        self.assertGreaterEqual(self.call("GET", "/alerts")[1]["reached"], 1)
        self.assertEqual(self.call("DELETE", f"/alerts/{aid}")[0], 200)
        self.assertEqual(self.call("GET", f"/alerts/{aid}")[0], 404)

    def test_validation(self):
        self.assertEqual(self.call("POST", "/alerts", {"code": "USD", "condition": "x", "target": 1})[0], 400)
        self.assertEqual(self.call("POST", "/alerts", {"code": "USD", "condition": "below", "target": "a"})[0], 400)
        self.assertEqual(self.call("GET", "/alerts/abc")[0], 400)
        self.assertEqual(self.call("GET", "/nothing")[0], 404)
        self.assertEqual(self.call("PUT", "/alerts")[0], 405)

    # ---------- реєстрація і окремі дані користувачів ----------
    def test_register_and_isolation(self):
        app.REGISTER_LIMIT = 100
        s, r = self.call("POST", "/register", {"name": "ivan"}, key=None)
        self.assertEqual(s, 201)
        ivan = r["api_key"]
        self.assertEqual(self.call("GET", "/me", key=ivan)[1]["api_key_name"], "ivan")
        self.assertEqual(self.call("POST", "/register", {"name": "ivan"}, key=None)[0], 409)
        self.assertEqual(self.call("POST", "/register", {"name": "a b"}, key=None)[0], 400)
        self.assertEqual(self.call("POST", "/register", {}, key=None)[0], 400)
        # сповіщення одного користувача не видно іншому
        _, a = self.call("POST", "/alerts", {"code": "USD", "condition": "below", "target": 30})
        self.assertEqual(self.call("GET", f"/alerts/{a['id']}", key=ivan)[0], 404)
        self.assertEqual(self.call("DELETE", f"/alerts/{a['id']}", key=ivan)[0], 404)
        self.assertEqual(self.call("GET", "/alerts", key=ivan)[1]["count"], 0)
        self.assertEqual(self.call("GET", f"/alerts/{a['id']}")[0], 200)
        # видалення облікового запису: ключ більше не працює
        self.assertEqual(self.call("DELETE", "/me", key=ivan)[0], 200)
        self.assertEqual(self.call("GET", "/me", key=ivan)[0], 401)

    def test_register_rate_limit(self):
        app.REGISTER_LIMIT = 2
        app._registrations.clear()
        codes = [self.call("POST", "/register", {"name": f"user{i}"}, key=None)[0] for i in range(3)]
        self.assertEqual(codes, [201, 201, 429])
        app.REGISTER_LIMIT = 100

    # ---------- недоступність НБУ ----------
    def test_nbu_down_without_cache_gives_503(self):
        nbu._fetch = boom
        nbu._fetch_range = boom
        self.assertEqual(self.call("GET", "/rates")[0], 503)
        self.assertEqual(self.call("GET", "/rates/USD/history")[0], 503)
        # обрані валюти і сповіщення при цьому працюють
        self.assertEqual(self.call("GET", "/favorites")[0], 200)
        self.assertEqual(self.call("GET", "/alerts")[0], 200)

    def test_nbu_down_with_cache_gives_stale(self):
        self.call("GET", "/rates")                 # наповнили кеш
        nbu._cache["fetched_at"] = 0.0             # кеш "застарів"
        nbu._fetch = boom
        s, r = self.call("GET", "/rates")
        self.assertEqual(s, 200)
        self.assertTrue(r["meta"]["stale"])


if __name__ == "__main__":
    unittest.main()
