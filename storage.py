"""Зберігання даних користувача у файлі data.json.

Структура файлу:
    {
      "favorites": [{"code": "USD", "added_at": "2026-12-19T10:00:00Z"}],
      "alerts": [{"id": 1, "code": "USD", "condition": "above", "target": 42.5,
                  "comment": "...", "created_at": "...", "updated_at": "..."}]
    }

favorites — обрані валюти (показуються на головній сторінці картками);
alerts    — сповіщення про курс: "повідом, коли USD стане вище 42.50".
"""
import json
import os
import threading
from datetime import datetime, timezone

DEFAULT_FAVORITES = ["USD", "EUR", "PLN", "GBP"]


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
            # Перший запуск: кілька популярних валют уже в обраних
            created = now_iso()
            data = {"favorites": [{"code": c, "added_at": created} for c in DEFAULT_FAVORITES]}
        data.setdefault("favorites", [])
        data.setdefault("alerts", [])
        return data

    def _save(self, data):
        # Пишемо у тимчасовий файл і атомарно підміняємо,
        # щоб при збої не лишився наполовину записаний data.json
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, self.path)

    # ---------- обрані валюти ----------
    def favorites(self):
        with self.lock:
            return self._load()["favorites"]

    def add_favorite(self, code):
        """Повертає запис або None, якщо валюта вже в обраних."""
        with self.lock:
            data = self._load()
            if any(f["code"] == code for f in data["favorites"]):
                return None
            item = {"code": code, "added_at": now_iso()}
            data["favorites"].append(item)
            self._save(data)
            return item

    def remove_favorite(self, code):
        with self.lock:
            data = self._load()
            kept = [f for f in data["favorites"] if f["code"] != code]
            if len(kept) == len(data["favorites"]):
                return False
            data["favorites"] = kept
            self._save(data)
            return True

    # ---------- сповіщення про курс ----------
    def alerts(self):
        with self.lock:
            return sorted(self._load()["alerts"], key=lambda a: -a["id"])

    def get_alert(self, alert_id):
        with self.lock:
            for a in self._load()["alerts"]:
                if a["id"] == alert_id:
                    return a
        return None

    def create_alert(self, code, condition, target, comment=""):
        with self.lock:
            data = self._load()
            alert = {
                "id": max((a["id"] for a in data["alerts"]), default=0) + 1,
                "code": code,
                "condition": condition,
                "target": target,
                "comment": comment,
                "created_at": now_iso(),
                "updated_at": now_iso(),
            }
            data["alerts"].append(alert)
            self._save(data)
            return alert

    def update_alert(self, alert_id, **fields):
        with self.lock:
            data = self._load()
            for a in data["alerts"]:
                if a["id"] == alert_id:
                    a.update({k: v for k, v in fields.items() if v is not None})
                    a["updated_at"] = now_iso()
                    self._save(data)
                    return a
        return None

    def delete_alert(self, alert_id):
        with self.lock:
            data = self._load()
            kept = [a for a in data["alerts"] if a["id"] != alert_id]
            if len(kept) == len(data["alerts"]):
                return False
            data["alerts"] = kept
            self._save(data)
            return True

    def is_readable(self):
        try:
            with self.lock:
                self._load()
            return True
        except (OSError, ValueError):
            return False
