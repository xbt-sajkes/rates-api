#!/usr/bin/env bash
# Оновлення на сервері: забрати новий код з git, оновити сайт і перезапустити службу.
# Запускати на сервері: ~/rates-api/deploy/deploy.sh
set -euo pipefail

cd "$(dirname "$0")/.."
git pull --ff-only
sudo mkdir -p /var/www/html/assets
sudo cp frontend/*.html /var/www/html/
sudo cp frontend/assets/* /var/www/html/assets/
sudo systemctl restart rates-api
sleep 1
curl -s http://127.0.0.1:8000/version
echo
