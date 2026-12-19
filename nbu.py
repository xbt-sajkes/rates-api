"""Зовнішнє джерело даних: офіційні курси валют Національного банку України.

API НБУ відкрите, ключ не потрібен. Використовуються три точки входу:

  1. Курси на сьогодні (усі валюти):
       https://bank.gov.ua/NBUStatService/v1/statdirectory/exchange?json
  2. Курси на конкретну дату (для зміни "за день"):
       https://bank.gov.ua/NBUStatService/v1/statdirectory/exchange?date=YYYYMMDD&json
     Відповідь 1 і 2 — масив об'єктів:
       {"r030": 840, "txt": "Долар США", "rate": 41.5, "cc": "USD", "exchangedate": "12.12.2026"}
  3. Курс однієї валюти за період (для графіка динаміки):
       https://bank.gov.ua/NBU_Exchange/exchange_site?start=YYYYMMDD&end=YYYYMMDD&valcode=usd&sort=exchangedate&order=asc&json
     Відповідь — масив об'єктів:
       {"exchangedate": "21.01.2026", "cc": "USD", "txt": "Долар США", "rate": 43.25,
        "units": 1, "rate_per_unit": 43.25, ...}

Що робимо, якщо НБУ недоступний:
  * відповіді кешуються в пам'яті, тож НБУ не смикається на кожен запит;
  * якщо НБУ не відповів (таймаут, помилка мережі, кривий JSON), а в кеші є
    старі дані — віддаємо їх з позначкою "stale": true;
  * якщо кешу немає взагалі — кидаємо SourceUnavailable, і API відповідає 503;
  * курси за минулу дату не змінюються, тому кешуються без обмеження часу.
"""
import json
import threading
import time
import urllib.request
from datetime import date, datetime, timedelta, timezone

TODAY_URL = "https://bank.gov.ua/NBUStatService/v1/statdirectory/exchange?json"
DATE_URL = "https://bank.gov.ua/NBUStatService/v1/statdirectory/exchange?date={d}&json"
RANGE_URL = ("https://bank.gov.ua/NBU_Exchange/exchange_site?start={start}&end={end}"
             "&valcode={code}&sort=exchangedate&order=asc&json")

CACHE_TTL = 600        # 10 хвилин; НБУ оновлює курс раз на день
FAIL_TTL = 60          # після помилки не пробуємо ту саму дату частіше, ніж раз на хвилину
TIMEOUT = 5            # секунд чекаємо відповіді НБУ
MAX_DAYS = 365         # найдовший період для графіка

_lock = threading.Lock()
_cache = {"rates": None, "fetched_at": 0.0, "last_error": None}
_by_date = {}          # "YYYYMMDD" -> {"USD": {...}}  (минулі дні, не змінюються)
_by_date_fail = {}     # "YYYYMMDD" -> час останньої невдалої спроби
_history = {}          # (code, start, end) -> {"points": [...], "fetched_at": t}


class SourceUnavailable(Exception):
    pass


# ---------------------------------------------------------------- HTTP до НБУ

def _get_json(url):
    req = urllib.request.Request(url, headers={"User-Agent": "rates-api/2.0"})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _parse_day(data):
    """Масив НБУ -> словник {"USD": {code, name, rate, date}}."""
    if not isinstance(data, list) or not data:
        raise ValueError("НБУ повернув неочікувану відповідь")
    rates = {}
    for item in data:
        rates[item["cc"]] = {
            "code": item["cc"],
            "name": item["txt"],
            "rate": item["rate"],      # скільки гривень за 1 одиницю валюти
            "date": item["exchangedate"],
        }
    return rates


def _fetch():
    """Курси на сьогодні. Окрема функція, щоб тести могли її підмінити."""
    return _parse_day(_get_json(TODAY_URL))


def _fetch_date(d):
    """Курси на дату d (рядок YYYYMMDD)."""
    return _parse_day(_get_json(DATE_URL.format(d=d)))


def _fetch_range(code, start, end):
    """Курс валюти code за період [start; end] -> [{"date": "dd.mm.yyyy", "rate": x}]."""
    data = _get_json(RANGE_URL.format(start=start, end=end, code=code.lower()))
    if not isinstance(data, list):
        raise ValueError("НБУ повернув неочікувану відповідь")
    points = []
    for item in data:
        rate = item.get("rate_per_unit")
        if rate is None:   # для валют, що котируються за 10/100 одиниць
            rate = item["rate"] / (item.get("units") or 1)
        points.append({"date": item["exchangedate"], "rate": rate})
    return points


# ---------------------------------------------------------------- допоміжне

def _iso(ts):
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if ts else None


def parse_nbu_date(s):
    """'12.12.2026' -> date(2026, 12, 12)."""
    return datetime.strptime(s, "%d.%m.%Y").date()


def _ymd(d):
    return d.strftime("%Y%m%d")


# ---------------------------------------------------------------- публічні функції

def get_rates():
    """Повертає (rates, meta). meta описує, звідки дані: свіжі чи з кешу."""
    with _lock:
        now = time.time()
        if _cache["rates"] and now - _cache["fetched_at"] < CACHE_TTL:
            return _cache["rates"], {"source": "cache", "stale": False,
                                     "fetched_at": _iso(_cache["fetched_at"])}
        try:
            rates = _fetch()
        except Exception as e:  # мережа, таймаут, поганий JSON — усе це "недоступний"
            _cache["last_error"] = f"{type(e).__name__}: {e}"
            if _cache["rates"]:
                return _cache["rates"], {"source": "cache", "stale": True,
                                         "fetched_at": _iso(_cache["fetched_at"]),
                                         "error": _cache["last_error"]}
            raise SourceUnavailable(_cache["last_error"])
        _cache.update(rates=rates, fetched_at=now, last_error=None)
        return rates, {"source": "nbu", "stale": False, "fetched_at": _iso(now)}


def get_rates_on(d):
    """Курси на минулу дату d (datetime.date) або None, якщо НБУ недоступний.
    Використовується лише для "зміни за день", тому помилка тут не критична."""
    key = _ymd(d)
    with _lock:
        if key in _by_date:
            return _by_date[key]
        if time.time() - _by_date_fail.get(key, 0) < FAIL_TTL:
            return None
        try:
            rates = _fetch_date(key)
        except Exception:
            _by_date_fail[key] = time.time()
            return None
        _by_date[key] = rates
        return rates


def previous_rates(rates):
    """Курси за день перед датою поточного курсу: (prev_rates, prev_date) або (None, None)."""
    any_rate = next(iter(rates.values()), None)
    if not any_rate:
        return None, None
    prev_day = parse_nbu_date(any_rate["date"]) - timedelta(days=1)
    prev = get_rates_on(prev_day)
    return prev, (prev_day.strftime("%d.%m.%Y") if prev else None)


def get_history(code, days, today=None):
    """Курс валюти за останні days днів: (points, meta)."""
    end = today or date.today()
    start = end - timedelta(days=days - 1)
    key = (code.upper(), _ymd(start), _ymd(end))
    with _lock:
        now = time.time()
        cached = _history.get(key)
        if cached and now - cached["fetched_at"] < CACHE_TTL:
            return cached["points"], {"source": "cache", "stale": False,
                                      "fetched_at": _iso(cached["fetched_at"])}
        try:
            points = _fetch_range(code, key[1], key[2])
        except Exception as e:
            err = f"{type(e).__name__}: {e}"
            if cached:
                return cached["points"], {"source": "cache", "stale": True,
                                          "fetched_at": _iso(cached["fetched_at"]), "error": err}
            raise SourceUnavailable(err)
        _history[key] = {"points": points, "fetched_at": now}
        if len(_history) > 200:            # щоб кеш не ріс безмежно
            oldest = min(_history, key=lambda k: _history[k]["fetched_at"])
            _history.pop(oldest)
        return points, {"source": "nbu", "stale": False, "fetched_at": _iso(now)}


def status():
    """Стан кешу для /health (сам НБУ тут не викликаємо)."""
    return {
        "cached": _cache["rates"] is not None,
        "fetched_at": _iso(_cache["fetched_at"]),
        "last_error": _cache["last_error"],
        "cached_days": len(_by_date),
        "cached_histories": len(_history),
    }


def reset():
    """Очистити всі кеші (використовується в тестах)."""
    with _lock:
        _cache.update(rates=None, fetched_at=0.0, last_error=None)
        _by_date.clear()
        _by_date_fail.clear()
        _history.clear()
