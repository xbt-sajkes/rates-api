"""Зберігання даних користувачів у файлі data.json.

Кожен користувач (ім'я ключа API) має власні обрані валюти і сповіщення:
    {
      "users": {
        "frontend": {
          "favorites": [{"code": "USD", "added_at": "2026-12-19T10:00:00Z"}],
          "alerts": [{"id": 1, "code": "USD", "condition": "above", "target": 42.5,
                      "comment": "...", "created_at": "...", "updated_at": "..."}]
        }
      },
      "next_alert_id": 2
    }

favorites — обрані валюти (показуються на головній сторінці картками);
alerts    — сповіщення про курс: "повідом, коли USD стане вище 42.50".
Ідентифікатори сповіщень наскрізні для всіх користувачів, але кожен
користувач бачить і змінює лише свої.
"""
import json
import os
import threading
from datetime import datetime, timezone

DEFAULT_FAVORITES = ["USD", "EUR", "PLN", "GBP"]
LEGACY_OWNER = "frontend"   # кому віддати дані зі старого формату файлу (без users)


def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class DataStore:
    def __init__(self, path):
        self.path = path
        # Сервер багатопотоковий, тому читання-зміна-запис файлу захищені замком,
        # щоб два одночасні запити не перезаписали зміни один одного.
        self.lock = threading.Lock()

    # ---------- робота з файлом ----------
    def _load(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                data = json.load(f)
        except FileNotFoundError:
            data = {}
        data.setdefault("users", {})
        # Старий формат (спільні favorites/alerts) переносимо до користувача frontend
        if "favorites" in data or "alerts" in data:
            data["users"].setdefault(LEGACY_OWNER, {
                "favorites": data.pop("favorites", []),
                "alerts": data.pop("alerts", []),
            })
            data.pop("favorites", None)
            data.pop("alerts", None)
        if "next_alert_id" not in data:
            ids = [a["id"] for u in data["users"].values() for a in u.get("alerts", [])]
            data["next_alert_id"] = max(ids, default=0) + 1
        return data

    def _user(self, data, user):
        """Розділ користувача; новий користувач отримує кілька популярних валют в обраних."""
        if user not in data["users"]:
            created = now_iso()
            data["users"][user] = {
                "favorites": [{"code": c, "added_at": created} for c in DEFAULT_FAVORITES],
                "alerts": [],
            }
        u = data["users"][user]
        u.setdefault("favorites", [])
        u.setdefault("alerts", [])
        return u

    def _save(self, data):
        # Пишемо у тимчасовий файл і атомарно підміняємо,
        # щоб при збої не лишився наполовину записаний data.json
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, self.path)

    # ---------- обрані валюти ----------
    def favorites(self, user):
        with self.lock:
            return self._user(self._load(), user)["favorites"]

    def add_favorite(self, user, code):
        """Повертає запис або None, якщо валюта вже в обраних."""
        with self.lock:
            data = self._load()
            u = self._user(data, user)
            if any(f["code"] == code for f in u["favorites"]):
                return None
            item = {"code": code, "added_at": now_iso()}
            u["favorites"].append(item)
            self._save(data)
            return item

    def remove_favorite(self, user, code):
        with self.lock:
            data = self._load()
            u = self._user(data, user)
            kept = [f for f in u["favorites"] if f["code"] != code]
            if len(kept) == len(u["favorites"]):
                return False
            u["favorites"] = kept
            self._save(data)
            return True

    # ---------- сповіщення про курс ----------
    def alerts(self, user):
        with self.lock:
            return sorted(self._user(self._load(), user)["alerts"], key=lambda a: -a["id"])

    def get_alert(self, user, alert_id):
        with self.lock:
            for a in self._user(self._load(), user)["alerts"]:
                if a["id"] == alert_id:
                    return a
        return None

    def create_alert(self, user, code, condition, target, comment=""):
        with self.lock:
            data = self._load()
            u = self._user(data, user)
            alert = {
                "id": data["next_alert_id"],
                "code": code,
                "condition": condition,
                "target": target,
                "comment": comment,
                "created_at": now_iso(),
                "updated_at": now_iso(),
            }
            data["next_alert_id"] += 1
            u["alerts"].append(alert)
            self._save(data)
            return alert

    def update_alert(self, user, alert_id, **fields):
        with self.lock:
            data = self._load()
            for a in self._user(data, user)["alerts"]:
                if a["id"] == alert_id:
                    a.update({k: v for k, v in fields.items() if v is not None})
                    a["updated_at"] = now_iso()
                    self._save(data)
                    return a
        return None

    def delete_alert(self, user, alert_id):
        with self.lock:
            data = self._load()
            u = self._user(data, user)
            kept = [a for a in u["alerts"] if a["id"] != alert_id]
            if len(kept) == len(u["alerts"]):
                return False
            u["alerts"] = kept
            self._save(data)
            return True

    # ---------- користувачі ----------
    def delete_user(self, user):
        """Видаляє всі дані користувача (при видаленні акаунта)."""
        with self.lock:
            data = self._load()
            if data["users"].pop(user, None) is not None:
                self._save(data)

    def is_readable(self):
        try:
            with self.lock:
                self._load()
            return True
        except (OSError, ValueError):
            return False
