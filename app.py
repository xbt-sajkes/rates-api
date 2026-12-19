#!/usr/bin/env python3
"""Rates API — курсова робота з «Мережних інформаційних технологій».

Сервіс офіційних курсів валют НБУ: курси на сьогодні зі зміною за день,
динаміка курсу за період, конвертер, обрані валюти і сповіщення про курс (CRUD).
Лише стандартна бібліотека Python.
Сервіс слухає 127.0.0.1:8000, назовні його відкриває Nginx через HTTPS
на api.serhii-menok.politechlinux.webuniverseua.com.
"""
import json
import os
import re
import subprocess
import sys
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import auth
import nbu
from storage import DataStore

APP_VERSION = "2.0.0"                     # статична версія, міняємо вручну при релізі
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
HOST = os.environ.get("API_HOST", "127.0.0.1")
PORT = int(os.environ.get("API_PORT", "8000"))
DATA_FILE = os.environ.get("DATA_FILE", os.path.join(BASE_DIR, "data.json"))
# Звідки браузеру дозволено звертатися до API (CORS). Кілька — через кому.
ALLOWED_ORIGINS = os.environ.get(
    "ALLOWED_ORIGINS",
    "https://serhii-menok.politechlinux.webuniverseua.com",
).split(",")
MAX_BODY = 64 * 1024
MAX_USERS = int(os.environ.get("MAX_USERS", "500"))       # скільки всього ключів можна мати
REGISTER_LIMIT = int(os.environ.get("REGISTER_LIMIT", "5"))  # реєстрацій з однієї IP-адреси за годину
STARTED_AT = time.time()
CONDITIONS = {"above": "вище", "below": "нижче"}

store = DataStore(DATA_FILE)
_registrations = {}          # IP-адреса -> список часів реєстрації (для обмеження частоти)
_reg_lock = threading.Lock()


def detect_git_commit():
    """Git-версія визначається автоматично при старті сервісу:
    виконуємо `git rev-parse --short HEAD` у папці проєкту.
    Тому на сервері код розгортається через `git clone` / `git pull`, а не scp."""
    try:
        r = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=BASE_DIR,
                           capture_output=True, text=True, timeout=3)
        if r.returncode == 0 and r.stdout.strip():
            return r.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pass
    return os.environ.get("GIT_COMMIT", "unknown")


GIT_COMMIT = detect_git_commit()


# ===================== маршрутизація =====================

class ApiError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


class Request:
    def __init__(self, params, query, body, key_name, client_ip=None):
        self.params = params        # з шляху: /alerts/{id} -> {"id": "5"}
        self.query = query          # з рядка запиту: ?q=abc -> {"q": "abc"}
        self.body = body            # розібраний JSON тіла
        self.key_name = key_name    # ім'я ключа (користувача), яким автентифіковано запит
        self.client_ip = client_ip  # IP клієнта (від Nginx у заголовку X-Real-IP)


ROUTES = []


def route(method, path, description, public=False):
    """Декоратор: реєструє ендпоінт. З цього ж списку будується карта ендпоінтів GET /.
    public=True — службовий ендпоінт, працює без ключа."""
    pattern = re.compile("^" + re.sub(r"\{(\w+)\}", r"(?P<\1>[^/]+)", path) + "$")

    def decorator(fn):
        ROUTES.append({"method": method, "path": path, "pattern": pattern,
                       "handler": fn, "public": public, "description": description})
        return fn
    return decorator


# ---------- допоміжні функції ----------

def rates_or_503():
    try:
        return nbu.get_rates()
    except nbu.SourceUnavailable as e:
        raise ApiError(503, f"Сервіс курсів НБУ недоступний: {e}")


def find_rate(rates, code):
    code = code.upper()
    if code == "UAH":
        return {"code": "UAH", "name": "Українська гривня", "rate": 1.0, "date": None}
    if code not in rates:
        raise ApiError(404, f"Валюту {code} не знайдено в курсах НБУ")
    return rates[code]


def with_change(rate, prev):
    """Додає до курсу зміну відносно попереднього дня (якщо вона відома)."""
    item = dict(rate)
    old = (prev or {}).get(rate["code"])
    if old and old["rate"]:
        diff = rate["rate"] - old["rate"]
        item["prev_rate"] = old["rate"]
        item["change"] = round(diff, 4) + 0.0          # + 0.0 прибирає "-0.0"
        item["change_pct"] = round(diff / old["rate"] * 100, 3) + 0.0
    else:
        item["prev_rate"] = item["change"] = item["change_pct"] = None
    return item


def body_code(req):
    code = (req.body or {}).get("code")
    if not isinstance(code, str) or not re.fullmatch(r"[A-Za-z]{3}", code.strip()):
        raise ApiError(400, 'Поле "code" обов\'язкове: трилітерний код валюти, наприклад "USD"')
    return code.strip().upper()


def alert_id(req):
    try:
        return int(req.params["id"])
    except ValueError:
        raise ApiError(400, "id має бути цілим числом")


def require_alert(req):
    alert = store.get_alert(req.key_name, alert_id(req))
    if alert is None:
        raise ApiError(404, "Сповіщення не знайдено")
    return alert


def alert_fields(req, required):
    """Перевіряє тіло POST/PUT /alerts. Для PUT поля необов'язкові."""
    body = req.body or {}
    out = {}
    if "code" in body or required:
        out["code"] = body_code(req)
    if "condition" in body or required:
        if body.get("condition") not in CONDITIONS:
            raise ApiError(400, 'Поле "condition" має бути "above" (вище) або "below" (нижче)')
        out["condition"] = body["condition"]
    if "target" in body or required:
        t = body.get("target")
        if isinstance(t, bool) or not isinstance(t, (int, float)) or t <= 0:
            raise ApiError(400, 'Поле "target" має бути додатним числом — рівень курсу в гривнях')
        out["target"] = float(t)
    if "comment" in body:
        c = body["comment"]
        if not isinstance(c, str) or len(c) > 200:
            raise ApiError(400, 'Поле "comment" має бути рядком до 200 символів')
        out["comment"] = c.strip()
    if not out:
        raise ApiError(400, 'Потрібне хоча б одне поле: "code", "condition", "target" або "comment"')
    return out


def alert_with_status(alert, rates):
    """Додає до сповіщення поточний курс і ознаку reached (чи спрацювало)."""
    item = dict(alert)
    cur = (rates or {}).get(alert["code"])
    if cur is None:
        item["current_rate"] = item["reached"] = None
    else:
        item["current_rate"] = cur["rate"]
        item["reached"] = (cur["rate"] >= alert["target"] if alert["condition"] == "above"
                           else cur["rate"] <= alert["target"])
    return item


def rates_soft():
    """Курси, якщо вони доступні; інакше None (для списків, яким курс не обов'язковий)."""
    try:
        return nbu.get_rates()
    except nbu.SourceUnavailable:
        return None, {"source": None, "stale": True, "error": "НБУ недоступний, кешу немає"}


# ===================== службові ендпоінти (без ключа) =====================

@route("GET", "/", "Карта ендпоінтів: перелік усіх ендпоінтів з описом", public=True)
def endpoint_map(req):
    return 200, {
        "service": "Rates API — курси валют НБУ",
        "auth": "Заголовок X-API-Key обов'язковий для всіх ендпоінтів, крім public",
        "endpoints": [
            {"method": r["method"], "path": r["path"],
             "public": r["public"], "description": r["description"]}
            for r in ROUTES
        ],
    }


@route("GET", "/version", "Версія застосунку і git-хеш коміту", public=True)
def version(req):
    return 200, {"version": APP_VERSION, "git_commit": GIT_COMMIT}


@route("GET", "/health", "Чи працює сервіс", public=True)
def health(req):
    ok = store.is_readable()
    return (200 if ok else 503), {
        "status": "ok" if ok else "degraded",
        "uptime_seconds": int(time.time() - STARTED_AT),
        "storage": "ok" if ok else "error",
        "nbu": nbu.status(),
    }


@route("POST", "/register", 'Реєстрація нового користувача, тіло {"name": "ivan"}; ключ показується один раз', public=True)
def register(req):
    name = (req.body or {}).get("name")
    if not isinstance(name, str) or not auth.NAME_RE.fullmatch(name.strip()):
        raise ApiError(400, "Ім'я користувача: від 3 до 32 символів — латинські літери, цифри, _ або -")
    name = name.strip()
    now = time.time()
    with _reg_lock:
        recent = [t for t in _registrations.get(req.client_ip, []) if now - t < 3600]
        if len(recent) >= REGISTER_LIMIT:
            raise ApiError(429, "Забагато реєстрацій з вашої адреси. Спробуйте через годину")
        if auth.count() >= MAX_USERS:
            raise ApiError(403, "Досягнуто ліміт користувачів сервісу")
        key = auth.register(name)
        if key is None:
            raise ApiError(409, f"Користувач {name} вже існує, оберіть інше ім'я")
        _registrations[req.client_ip] = recent + [now]
    return 201, {"name": name, "api_key": key,
                 "note": "Збережіть ключ: повторно він не показується"}


# ===================== основні ендпоінти (з ключем) =====================

@route("GET", "/me", "Ім'я користувача (ключа), автор і група")
def me(req):
    return 200, {"api_key_name": req.key_name, "author": "Сергій Меньок", "group": "КІСК-12"}


@route("DELETE", "/me", "Видалити свій обліковий запис: ключ, обрані валюти і сповіщення")
def delete_me(req):
    auth.revoke(req.key_name)
    store.delete_user(req.key_name)
    return 200, {"deleted": req.key_name}


# ---------- курси ----------

@route("GET", "/rates", "Усі курси НБУ на сьогодні зі зміною за день; фільтр ?q=долар")
def list_rates(req):
    rates, meta = rates_or_503()
    prev, prev_date = nbu.previous_rates(rates)
    meta = {**meta, "prev_date": prev_date}
    favs = {f["code"] for f in store.favorites(req.key_name)}
    items = [{**with_change(r, prev), "favorite": r["code"] in favs}
             for r in sorted(rates.values(), key=lambda r: r["code"])]
    q = req.query.get("q")
    if q:
        q = q.lower()
        items = [r for r in items if q in r["code"].lower() or q in r["name"].lower()]
    return 200, {"meta": meta, "count": len(items), "rates": items}


@route("GET", "/rates/{code}", "Курс однієї валюти зі зміною за день, наприклад /rates/USD")
def get_rate(req):
    rates, meta = rates_or_503()
    rate = find_rate(rates, req.params["code"])
    prev, prev_date = nbu.previous_rates(rates)
    return 200, {"meta": {**meta, "prev_date": prev_date}, **with_change(rate, prev)}


@route("GET", "/rates/{code}/history", "Динаміка курсу за період: ?days=30 (від 7 до 365)")
def rate_history(req):
    code = req.params["code"].upper()
    if not re.fullmatch(r"[A-Z]{3}", code) or code == "UAH":
        raise ApiError(400, "Потрібен трилітерний код іноземної валюти, наприклад USD")
    try:
        days = int(req.query.get("days", "30"))
    except ValueError:
        raise ApiError(400, "days має бути цілим числом")
    if not 7 <= days <= nbu.MAX_DAYS:
        raise ApiError(400, f"days має бути від 7 до {nbu.MAX_DAYS}")
    try:
        points, meta = nbu.get_history(code, days)
    except nbu.SourceUnavailable as e:
        raise ApiError(503, f"Сервіс курсів НБУ недоступний: {e}")
    if not points:
        raise ApiError(404, f"НБУ не має курсу {code} за цей період")
    values = [p["rate"] for p in points]
    first, last = values[0], values[-1]
    stats = {
        "min": min(values), "max": max(values),
        "avg": round(sum(values) / len(values), 4),
        "first": first, "last": last,
        "change": round(last - first, 4) + 0.0,        # + 0.0 прибирає "-0.0"
        "change_pct": round((last - first) / first * 100, 3) + 0.0 if first else None,
    }
    return 200, {"meta": meta, "code": code, "days": days,
                 "count": len(points), "stats": stats, "points": points}


@route("GET", "/convert", "Конвертація: ?from=USD&to=EUR&amount=100 (UAH теж можна)")
def convert(req):
    src = req.query.get("from", "").upper()
    dst = req.query.get("to", "UAH").upper()
    if not src:
        raise ApiError(400, "Параметр from обов'язковий")
    try:
        amount = float(req.query.get("amount", "1"))
    except ValueError:
        raise ApiError(400, "amount має бути числом")
    if amount <= 0:
        raise ApiError(400, "amount має бути більшим за 0")
    rates, meta = rates_or_503()
    r_from, r_to = find_rate(rates, src), find_rate(rates, dst)
    # через гривню: amount * (грн за 1 src) / (грн за 1 dst)
    result = amount * r_from["rate"] / r_to["rate"]
    return 200, {"meta": meta, "from": src, "to": dst, "amount": amount,
                 "rate": round(r_from["rate"] / r_to["rate"], 6),
                 "result": round(result, 4)}


# ---------- обрані валюти ----------

@route("GET", "/favorites", "Обрані валюти з поточним курсом і зміною за день")
def list_favorites(req):
    rates, meta = rates_soft()
    prev = nbu.previous_rates(rates)[0] if rates else None
    items = []
    for f in store.favorites(req.key_name):
        r = (rates or {}).get(f["code"])
        items.append({**f, **(with_change(r, prev) if r else {"rate": None})})
    return 200, {"meta": meta, "count": len(items), "favorites": items}


@route("POST", "/favorites", 'Додати валюту в обрані, тіло {"code": "USD"}')
def add_favorite(req):
    code = body_code(req)
    rates, _ = rates_soft()
    if rates is not None and code not in rates:
        raise ApiError(404, f"Валюту {code} не знайдено в курсах НБУ")
    item = store.add_favorite(req.key_name, code)
    if item is None:
        raise ApiError(409, f"Валюта {code} вже в обраних")
    return 201, item


@route("DELETE", "/favorites/{code}", "Прибрати валюту з обраних")
def remove_favorite(req):
    code = req.params["code"].upper()
    if not store.remove_favorite(req.key_name, code):
        raise ApiError(404, f"Валюти {code} немає в обраних")
    return 200, {"deleted": code}


# ---------- сповіщення про курс (CRUD) ----------

@route("GET", "/alerts", "Сповіщення про курс: поточний курс і ознака reached (спрацювало)")
def list_alerts(req):
    rates, meta = rates_soft()
    items = [alert_with_status(a, rates) for a in store.alerts(req.key_name)]
    return 200, {"meta": meta, "count": len(items),
                 "reached": sum(1 for a in items if a["reached"]), "alerts": items}


@route("POST", "/alerts", 'Створити сповіщення, тіло {"code", "condition": "above"|"below", "target", "comment"}')
def create_alert(req):
    f = alert_fields(req, required=True)
    rates, _ = rates_soft()
    if rates is not None and f["code"] not in rates:
        raise ApiError(404, f"Валюту {f['code']} не знайдено в курсах НБУ")
    alert = store.create_alert(req.key_name, f["code"], f["condition"], f["target"], f.get("comment", ""))
    return 201, alert_with_status(alert, rates)


@route("GET", "/alerts/{id}", "Одне сповіщення за id")
def get_alert(req):
    alert = require_alert(req)
    return 200, alert_with_status(alert, rates_soft()[0])


@route("PUT", "/alerts/{id}", "Змінити сповіщення (будь-які з полів code, condition, target, comment)")
def update_alert(req):
    require_alert(req)
    f = alert_fields(req, required=False)
    rates, _ = rates_soft()
    if "code" in f and rates is not None and f["code"] not in rates:
        raise ApiError(404, f"Валюту {f['code']} не знайдено в курсах НБУ")
    return 200, alert_with_status(store.update_alert(req.key_name, alert_id(req), **f), rates)


@route("DELETE", "/alerts/{id}", "Видалити сповіщення")
def delete_alert(req):
    if not store.delete_alert(req.key_name, alert_id(req)):
        raise ApiError(404, "Сповіщення не знайдено")
    return 200, {"deleted": alert_id(req)}


# ===================== HTTP-обробник =====================

class Handler(BaseHTTPRequestHandler):
    server_version = "RatesAPI/" + APP_VERSION

    def do_GET(self):
        self.dispatch("GET")

    def do_POST(self):
        self.dispatch("POST")

    def do_PUT(self):
        self.dispatch("PUT")

    def do_DELETE(self):
        self.dispatch("DELETE")

    def do_OPTIONS(self):
        # Preflight-запит браузера перед POST/PUT/DELETE або запитом із X-API-Key.
        # Браузер не додає в нього наш ключ, тому OPTIONS ключа не потребує.
        self.send_response(204)
        self.send_cors_headers()
        self.send_header("Content-Length", "0")
        self.end_headers()

    # ---------- основна логіка ----------
    def dispatch(self, method):
        url = urlparse(self.path)
        path = url.path.rstrip("/") or "/"
        query = {k: v[0] for k, v in parse_qs(url.query).items()}

        path_exists = False
        for r in ROUTES:
            m = r["pattern"].match(path)
            if not m:
                continue
            path_exists = True
            if r["method"] != method:
                continue
            try:
                key_name = None
                if not r["public"]:
                    key_name = auth.check(self.headers.get("X-API-Key"))
                    if key_name is None:
                        raise ApiError(401, "Відсутній або неправильний ключ API (заголовок X-API-Key)")
                body = self.read_json() if method in ("POST", "PUT") else None
                ip = self.headers.get("X-Real-IP") or self.client_address[0]
                status, data = r["handler"](Request(m.groupdict(), query, body, key_name, ip))
            except ApiError as e:
                status, data = e.status, {"error": e.message}
            except Exception:
                traceback.print_exc()
                status, data = 500, {"error": "Внутрішня помилка сервера"}
            return self.send_json(status, data)

        if path_exists:
            self.send_json(405, {"error": f"Метод {method} не підтримується для {path}"})
        else:
            self.send_json(404, {"error": "Ендпоінт не знайдено. Перелік: GET /"})

    def read_json(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length == 0:
            return None
        if length > MAX_BODY:
            raise ApiError(413, "Тіло запиту завелике")
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise ApiError(400, "Тіло запиту має бути коректним JSON")
        if not isinstance(data, dict):
            raise ApiError(400, "Тіло запиту має бути JSON-об'єктом")
        return data

    def send_cors_headers(self):
        origin = self.headers.get("Origin")
        if origin in ALLOWED_ORIGINS:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, DELETE, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, X-API-Key")

    def send_json(self, status, data):
        body = json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_cors_headers()
        self.end_headers()
        self.wfile.write(body)


def main():
    server = ThreadingHTTPServer((HOST, PORT), Handler)
    print(f"Rates API {APP_VERSION} ({GIT_COMMIT}) на http://{HOST}:{PORT}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    sys.exit(main())
