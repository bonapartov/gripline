# Gripline

Сайт карт-федерации: Django 5.2 + Wagtail 7.3 / CodeRed CRX, PostgreSQL.
Публикует новости, матчасть, чемпионаты, этапы, результаты и рейтинги пилотов,
содержит личные кабинеты (пилот, команда, организатор), заявки на этапы и API
мобильного приложения GripLine SetupKart.

Живой сайт: https://gripline.ru

## Документация

- `CLAUDE.md` — структура репозитория, сервер, деплой, сквозные правила и список
  тематических документов `docs/claude/`.
- `DESIGN_SYSTEM.md` — дизайн-система и токены CSS.
- `docs/claude/` — подробности по фичам (рейтинги, заявки, SetupKart, обратная
  связь, трассы, погода и т. д.).

## Локальный запуск

```bash
python -m venv venv && source venv/bin/activate
pip install -r requirements.txt -r requirements-dev.txt
python manage.py migrate --settings=mysite.settings.local
python manage.py runserver --settings=mysite.settings.local
```

`manage.py` по умолчанию использует `mysite.settings.dev` (и импортирует
`mysite/settings/local.py`, если он есть); на сервере явно задаётся
`DJANGO_SETTINGS_MODULE=mysite.settings.prod`.

## Проверки

```bash
pytest --no-cov -p no:cacheprovider
ruff check .
```
