# Курсомір — Rates API

Курсова робота з дисципліни «Мережні інформаційні технології».
Виконав: Меньок Сергій, група КІСК-12.

Власний API-сервіс офіційних курсів валют Національного банку України та сайт на три сторінки, що з ним працює.

- **Сайт:** https://serhii-menok.politechlinux.webuniverseua.com
- **API:** https://api.serhii-menok.politechlinux.webuniverseua.com
- **Сервер:** Microsoft Azure, Ubuntu 24.04, Nginx + systemd
- **Мова:** Python 3, лише стандартна бібліотека (`http.server`), сторонні пакети не потрібні

## Що вміє

| Сторінка сайту | Що на ній |
|---|---|
| **Курси** (`index.html`) | Курси НБУ на сьогодні, зміна до попереднього дня, картки обраних валют, пошук, фільтри «зросли / знизились», сортування |
| **Конвертер** (`converter.html`) | Перерахунок між будь-якими валютами НБУ і гривнею, обмін місцями, швидкі суми, сума в усіх обраних валютах |
| **Динаміка** (`dynamics.html`) | Графік курсу за 7 / 30 / 90 / 365 днів, мінімум, максимум, середній; сповіщення про курс («повідом, коли USD впаде нижче 40») — ті, що спрацювали, показуються жовтою смугою на всіх сторінках |

## Структура

| Файл | Що робить |
|---|---|
| `app.py` | HTTP-сервер, маршрутизація, усі ендпоінти, CORS, версія |
| `auth.py` | Перевірка ключа API, створення та видалення ключів |
| `storage.py` | Обрані валюти і сповіщення кожного користувача в `data.json` |
| `nbu.py` | Зовнішнє джерело: курси НБУ на сьогодні, на дату і за період, кеш, поведінка при недоступності |
| `frontend/` | Сайт: 3 сторінки + `assets/style.css`, `assets/common.js` |
| `deploy/` | Конфіг Nginx, служба systemd, скрипт оновлення |
| `tests/test_api.py` | Автотести (13) |

## Користувачі й автентифікація

Усі основні ендпоінти потребують заголовка `X-API-Key`. Без ключа або з неправильним ключем відповідь `401`.
Службові ендпоінти (`/`, `/version`, `/health`, `POST /register`) працюють без ключа.

Ключ API — це і є користувач. Створити його можна прямо на сайті («Створити користувача»)
або запитом `POST /register {"name": "ivan"}`: сервер поверне ключ один раз. У кожного користувача
власні обрані валюти і сповіщення. З однієї IP-адреси — не більше 5 реєстрацій на годину
(`REGISTER_LIMIT`), усього — до 500 користувачів (`MAX_USERS`). Свій обліковий запис можна
видалити: `DELETE /me` або кнопка в меню ключа.

Ключі лежать на сервері у `keys.json` (не в git) у вигляді SHA-256 хешів. Керування з консолі:

```bash
python3 auth.py new frontend     # створити ключ, показується один раз
python3 auth.py list
python3 auth.py revoke frontend
```

## Карта ендпоінтів

Динамічна версія: `GET /` повертає цей самий перелік у JSON.

### Службові (без ключа)

| Метод | Шлях | Опис |
|---|---|---|
| GET | `/` | Карта ендпоінтів |
| GET | `/version` | `{"version": "2.0.0", "git_commit": "a1b2c3d"}` |
| GET | `/health` | Стан сервісу, сховища і кешу НБУ |
| POST | `/register` | `{"name": "ivan"}` → `201 {name, api_key}`; `409` якщо ім'я зайняте, `429` якщо забагато спроб |

### Основні (потрібен `X-API-Key`) — 14

| # | Метод | Шлях | Приймає | Повертає |
|---|---|---|---|---|
| 1 | GET | `/me` | — | ім'я користувача (ключа), автор, група |
| 1а | DELETE | `/me` | — | видалити свій обліковий запис і дані |
| 2 | GET | `/rates` | `?q=долар` | усі курси + `change`, `change_pct`, `favorite`, `meta` |
| 3 | GET | `/rates/{code}` | — | курс однієї валюти зі зміною за день |
| 4 | GET | `/rates/{code}/history` | `?days=30` (7…365) | `{points: [{date, rate}], stats: {min, max, avg, change, …}}` |
| 5 | GET | `/convert` | `?from=USD&to=EUR&amount=100` | `{from, to, amount, rate, result}` |
| 6 | GET | `/favorites` | — | обрані валюти з поточним курсом |
| 7 | POST | `/favorites` | `{"code": "USD"}` | `201`; `409` якщо вже є |
| 8 | DELETE | `/favorites/{code}` | — | `{"deleted": "USD"}` |
| 9 | GET | `/alerts` | — | сповіщення з `current_rate` і `reached` (спрацювало) |
| 10 | POST | `/alerts` | `{"code", "condition": "above"\|"below", "target", "comment"}` | створений, `201` |
| 11 | GET | `/alerts/{id}` | — | сповіщення або `404` |
| 12 | PUT | `/alerts/{id}` | будь-які з полів вище | змінений |
| 13 | DELETE | `/alerts/{id}` | — | `{"deleted": id}` |

Коди помилок: `400` некоректні дані, `401` немає ключа, `403` ліміт користувачів, `404` не знайдено, `405` метод не підтримується, `409` конфлікт, `413` завелике тіло, `429` забагато реєстрацій, `503` НБУ недоступний і кешу немає. Тіло помилки: `{"error": "опис"}`.

### Приклади

```bash
API=https://api.serhii-menok.politechlinux.webuniverseua.com
KEY=ваш_ключ

curl $API/version
curl -i $API/rates                                    # 401
curl -H "Content-Type: application/json" -d '{"name":"ivan"}' $API/register   # новий користувач
curl -H "X-API-Key: $KEY" $API/rates/USD
curl -H "X-API-Key: $KEY" "$API/rates/EUR/history?days=90"
curl -H "X-API-Key: $KEY" "$API/convert?from=USD&to=PLN&amount=250"
curl -H "X-API-Key: $KEY" -H "Content-Type: application/json" \
     -d '{"code":"CHF"}' $API/favorites
curl -H "X-API-Key: $KEY" -H "Content-Type: application/json" \
     -d '{"code":"USD","condition":"below","target":40.5,"comment":"купити"}' $API/alerts
curl -X PUT -H "X-API-Key: $KEY" -H "Content-Type: application/json" \
     -d '{"target":40.8}' $API/alerts/1
curl -X DELETE -H "X-API-Key: $KEY" $API/alerts/1
```

## Зовнішнє джерело даних

Відкрите API НБУ (без ключа):

- курси на сьогодні — `https://bank.gov.ua/NBUStatService/v1/statdirectory/exchange?json`;
- курси на дату (для зміни за день) — `…/exchange?date=YYYYMMDD&json`;
- курс валюти за період (для графіка) — `https://bank.gov.ua/NBU_Exchange/exchange_site?start=YYYYMMDD&end=YYYYMMDD&valcode=usd&sort=exchangedate&order=asc&json`.

Курси на сьогодні і періоди кешуються на 10 хвилин, курси за минулі дати — без обмеження (вони не змінюються).
Якщо НБУ недоступний, API віддає дані з кешу з `"stale": true`, а якщо кешу ще немає — `503`.
Обрані валюти і сповіщення при цьому продовжують працювати.

## Запуск локально

```bash
python3 auth.py new local
ALLOWED_ORIGINS=http://localhost:5500 python3 app.py      # API на http://127.0.0.1:8000
cd frontend && python3 -m http.server 5500                # сайт на http://localhost:5500
python3 -m unittest discover tests                        # тести
```

Локально сайт сам звертається до `http://127.0.0.1:8000` (див. `frontend/assets/common.js`).

## Розгортання на сервері

Код розгортається через `git clone`, щоб на сервері була папка `.git` і `/version` міг визначити хеш коміту.

```bash
# 1. Код
cd ~ && git clone https://github.com/xbt-sajkes/rates-api.git
cd rates-api
python3 auth.py new frontend                  # ключ для сайту (показується один раз)

# 2. Служба (якщо на порту 8000 працює інша служба — спершу зупиніть її)
sudo cp deploy/rates-api.service /etc/systemd/system/rates-api.service
sudo systemctl daemon-reload
sudo systemctl enable --now rates-api
curl http://127.0.0.1:8000/version

# 3. Nginx
sudo cp deploy/nginx-api.conf /etc/nginx/sites-available/api
sudo ln -sf /etc/nginx/sites-available/api /etc/nginx/sites-enabled/api
sudo nginx -t && sudo systemctl reload nginx

# 4. Сайт (3 сторінки + assets)
sudo mkdir -p /var/www/html/assets
sudo cp frontend/*.html /var/www/html/
sudo cp frontend/assets/* /var/www/html/assets/
```

Подальші оновлення: `git push` з ноутбука, потім на сервері `./deploy/deploy.sh`.
