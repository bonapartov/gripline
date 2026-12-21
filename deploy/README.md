# Деплой Gripline

Прод: VPS root@92.63.192.42, код в `/www/wwwroot/gripline.ru`, ветка `main`.

- `deploy.sh` (в корне репозитория) — штатный деплой после `git push`: pull,
  зависимости, проверка дрейфа миграций, бэкап БД в `/var/backups/gripline/`,
  collectstatic, migrate, рестарт сервисов.
- `nginx/gripline.conf` — основной server-блок сайта (копия
  `/etc/nginx/sites-available/gripline`, каноничная версия — здесь).
  X-Frame-Options выставляется только здесь (referer-логика для Вебвизора
  Метрики), в Django глобальная XFrameOptionsMiddleware отключена.
- `nginx/catchall.conf` — 301 на gripline.ru для чужих Host (default_server).
- `nginx/setupkart.conf` — server-блок API SetupKart.
- `systemd/gripline.service` — Django (gunicorn, 3 воркера).
- `systemd/gripline-setupkart.service` — API SetupKart.
- `systemd/gripline-feedback-bot.service` — бот обратной связи
  (`manage.py run_feedback_bot`).
- `manage.py` по умолчанию использует `mysite.settings.dev`; systemd-юниты,
  `deploy.sh` и cron-команды должны явно задавать `DJANGO_SETTINGS_MODULE=mysite.settings.prod`.

После правок конфигов на сервере: `nginx -t && systemctl reload nginx`,
юниты: `systemctl daemon-reload && systemctl restart <unit>`. Копии на
сервере и в репозитории держим синхронными — правим здесь, переносим туда.
