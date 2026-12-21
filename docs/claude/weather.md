# Погода этапов

> Перенесено из `CLAUDE.md` 27.10.2026 без изменений текста. Общие правила проекта — в `CLAUDE.md`.

## Погода этапов — заранее, по cron (11.10.2026)

Страницы (главная, этап, группа результатов) **не ходят в Open-Meteo** — читают `WeatherWidgetSnapshot` (миграция `0078`). Заполняет `manage.py refresh_weather_widgets` (cron `0 */3 * * *` с `DJANGO_SETTINGS_MODULE=mysite.settings.prod`, реестр `JOBS`): прогноз — каждый запуск, оценка по прошлым годам — раз в сутки, архив прошедшего дня — один раз; неудачный запрос не стирает прежний снимок, снимки исчезнувших этапов удаляются. Это таблица, а не кэш: `clear_wagtail_cache` чистит весь default-кэш (файловый) и стирал бы погоду. Причина: недоступный Open-Meteo при рендере главной (до 5 запросов по 10 с) превышал таймаут gunicorn → Internal Server Error.

С сервера прямые соединения с Open-Meteo (Hetzner) то проходят, то обрываются — запросы идут через Xray/VPN (галочка `WeatherSettings.use_vpn`, миграция `0079`, адрес — `VpnSettings`). Таймаут `(3, 8)`; после двух сетевых ошибок подряд адрес (архив и прогноз — отдельно) не опрашивается 5 минут. `backfill_weather` (архив в `RaceClassResultGroup`) тоже ходит через прокси. Погода не запрашивается в `post_save` группы результатов — только этой командой/`refresh_weather_widgets`.

Архив в поля `RaceClassResultGroup` добирается по cron раз в сутки: `40 4 * * * cd /www/wwwroot/gripline.ru && DJANGO_SETTINGS_MODULE=mysite.settings.prod venv/bin/python manage.py backfill_weather >> /var/log/gripline-weather-backfill.log 2>&1` (реестр `JOBS`).
