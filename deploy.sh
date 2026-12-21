#!/bin/bash
# Деплой на продакшн сервер
# Использование: ./deploy.sh
# Запускать ПОСЛЕ git push origin main

set -e

SERVER="root@92.63.192.42"
REMOTE_DIR="/www/wwwroot/gripline.ru"

echo "→ Обновляем код..."
ssh "$SERVER" "cd $REMOTE_DIR && git pull origin main"

echo "→ Устанавливаем зависимости..."
ssh "$SERVER" "cd $REMOTE_DIR && source venv/bin/activate && pip install -r requirements.txt"

echo "→ Проверяем, что миграции соответствуют моделям..."
ssh "$SERVER" "cd $REMOTE_DIR && source venv/bin/activate && DJANGO_SETTINGS_MODULE=mysite.settings.prod python manage.py makemigrations --check --dry-run"

echo "→ Бэкап БД перед миграциями (храним 7 последних)..."
ssh "$SERVER" "cd $REMOTE_DIR && mkdir -p /var/backups/gripline && DB_NAME=\$(grep -E '^POSTGRES_DB=' .env | cut -d= -f2-) && runuser -u postgres -- pg_dump -Fc \"\$DB_NAME\" > \"/var/backups/gripline/\$DB_NAME-\$(date +%Y%m%d-%H%M%S).dump\" && ls -t /var/backups/gripline/*.dump | tail -n +8 | xargs -r rm --"

echo "→ Обновляем статику..."
ssh "$SERVER" "cd $REMOTE_DIR && source venv/bin/activate && DJANGO_SETTINGS_MODULE=mysite.settings.prod python manage.py collectstatic --noinput"

echo "→ Применяем миграции..."
ssh "$SERVER" "cd $REMOTE_DIR && source venv/bin/activate && DJANGO_SETTINGS_MODULE=mysite.settings.prod python manage.py migrate"

echo "→ Перезапускаем Django..."
ssh "$SERVER" "systemctl restart gripline"

echo "→ Перезапускаем API приложения SetupKart..."
ssh "$SERVER" "systemctl restart gripline-setupkart"

echo "✓ Деплой завершён"
