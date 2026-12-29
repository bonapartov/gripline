# Платный контент и подписка

Реализовано 29.12.2026. Платная статья — обычная `ArticlePage`: открытая часть
видна всем и индексируется, продолжение — только активным подписчикам.
Старые статьи в платные не переводятся; отдельного раздела платных материалов
нет (платные статьи живут в общих лентах с меткой).

## Модель и доступ

- `ArticlePage.is_paid` — флаг «Платная статья» (чекбокс в админке).
- Блок `PaywallBlock` (StaticBlock) в `ArticlePage.body` — блок-разделитель
  «Обрыв платной части (Paywall)». Редактор ставит его в точке обрыва.
  В `ArticlePageForm.clean()` — валидация: у платной статьи маркер обязателен.
- `ArticlePage.get_context()`:
  - подписчик (и staff, и preview) видит все блоки, маркер не выводится;
  - остальные (включая анонимов и поисковых ботов) — только блоки до маркера,
    закрытых блоков нет в HTML вообще; в шаблон передаётся
    `article_body_blocks` и `article_paywall_locked`;
  - если `is_paid=True`, а маркера нет — безопасный фолбэк: тело не выводится
    (только шапка/лид + CTA).
- `ArticlePage.body_preview` и `seo_description` для платной статьи отдают
  только открытую часть (без маркера — пусто), чтобы закрытый текст не утёк
  в meta description/OG/поиск/карточки.
- `seo_struct_article_dict` добавляет `isAccessibleForFree: false` и `hasPart`
  с `cssSelector: .gl-paywall-cta` для платной статьи.
- `SubscriptionSettings.enabled=False` — платный режим выключен, всё открыто.

## Подписка и оплата

- `SubscriptionSettings` (singleton, Wagtail Admin → Подписка → Настройки):
  цена, срок (по умолчанию 365 дн.), за сколько дней напоминать, иконка
  платной статьи (Wagtail Image), тексты CTA у обрыва и страницы «Подписка».
- `Subscription` (one-to-one с User): `started_at`, `paid_until`, `auto_renew`,
  реквизиты провайдера; `is_active` / `days_left`.
- `Payment`: история платежей (pending/succeeded/canceled/refunded).
- `SubscriptionNotification`: журнал уведомлений (тип, канал, статус, ошибка).
- `website/services/subscriptions.py`: `has_active_subscription(user)`,
  `activate_subscription(...)`.
- `website/services/payments.py`: провайдер-независимый слой.
  - `get_provider()` сейчас возвращает `ManualProvider` (ручной режим):
    «Оформить подписку» создаёт Payment «Ожидает оплаты», администратор в
    админке (Подписка → Платежи → кнопка «Отметить оплаченным») активирует
    подписку и рассылает подтверждение.
  - **Эмулятор оплаты для тестов**: на странице «Моя подписка» у ожидающего
    платежа есть кнопка «Оплатить» (POST `action=emulate_pay` в
    `subscription_account`) — эмулирует успешную оплату (`mark_payment_succeeded`),
    после неё статус платежа показывается как «Оплачено». Заменяется кнопкой
    реального провайдера при его подключении.
  - Для будущего провайдера (ЮKassa / CloudPayments / Т-Банк) нужно добавить
    класс-наследник `PaymentProvider`: `create_payment`, `charge_subscription`,
    `cancel_subscription`, `handle_webhook`. Решение о провайдере отложено до
    сравнения комиссий (собраны 29.12.2026: ЮKassa 2,8 % + 1 % за чек по
    акции до 01.04.2027 при «Чеках от ЮKassa»; CloudPayments ~2,6 % ориентир;
    Т-Банк индивидуально; НДС 22 % на комиссию эквайринга с 2026 — 425-ФЗ).
  - `mark_payment_succeeded(payment)` идемпотентно активирует подписку и
    отправляет письмо; `mark_payment_failed` / `process_due_renewals` —
    заготовки для автопродления (в manual-режиме не списывают).
  - Вебхук: `/subscription/webhook/<provider_code>/` (для manual — 404).
- `website/services/subscription_notifications.py`: письма на базе общего
  макета `templates/emails/base.html` — `subscription_payment_success`,
  `subscription_reminder`, `subscription_payment_failed`; каждая отправка
  пишется в `SubscriptionNotification` (статус sent/error + текст ошибки).
- Команды (cron, только с `--dry-run` на проде при ручном запуске):
  - `python manage.py subscription_reminders [--dry-run]` — напоминания
    подписчикам, у которых осталось ≤ reminder_days_before дней (повторно в
    тот же период не шлёт);
  - `python manage.py subscription_renewals [--dry-run]` — автопродление
    (пока manual-режим — сообщает, что провайдер не подключён).
  - На проде стоят в crontab root (systemd-cron): `subscription_reminders` —
    ежедневно 10:15, `subscription_renewals` — ежедневно 10:30 (MSK);
    логи — `/var/log/gripline-subscription-reminders.log` и
    `/var/log/gripline-subscription-renewals.log`.

## Страницы

- `/subscription/` — публичная страница «Подписка» (Wagtail-шаблон
  `website/subscription_page.html`; контент из `SubscriptionSettings`):
  цена, что входит, кнопка оформления; для гостя — регистрация/вход читателя.
- `/subscription/account/` — «Моя подписка» для всех авторизованных (не
  привязана к пилотскому ЛК): статус, срок, переключатель автопродления,
  история платежей.
- `/subscription/checkout/` (POST) — создать заявку на оплату.

## Метка платной статьи

`SubscriptionSettings.icon` (одна иконка на все платные статьи) выводится:
- в шапке страницы статьи (`paid_badge.html`);
- в списках и карточках: ленты `/news/` и `/matchast/`
  (`article_index_page.html`), главная (`home_page.html`), поиск
  (`article_page.search.html`), мини-карточки/похожие (`article_page.mini.html`);
- у обрыва в CTA (`paywall_cta.html`); клик ведёт на
  `SubscriptionSettings.subscription_page_url`; `alt` — «Платный материал».

## Регистрация читателя (без пилотской заявки)

- `accounts.models.ReaderEmailCode` — одноразовый 6-значный код на 15 минут
  (максимум 5 попыток), старые коды при повторной отправке гасятся.
- `/accounts/register/reader/` — шаг 1: email → код на почту
  (`templates/emails/reader_code.html`).
- `/accounts/register/reader/confirm/` — шаг 2: код + пароль → создаётся
  `User` (username=email), `UserProfile.roles = ['reader']`,
  `email_verified=True`, вход и редирект на «Моя подписка» (или `next`).
- В `accounts/urls.py` имена `reader_register`, `reader_register_confirm`.

## Админка

Wagtail Admin → «Подписка» (`website/wagtail_hooks.py`, `SubscriptionGroup`):
- **Настройки** — `SubscriptionSettings` (singleton).
- **Подписчики** — список с email, статусом, `paid_until`, автопродлением,
  последним платежом/датой и последним уведомлением (успех/ошибка).
- **Платежи** — фильтры по статусу/провайдеру, действие «Отметить
  оплаченными (активировать подписку)».
- **Уведомления** — журнал отправок (тип, канал, статус, ошибка).

## Кэш

`wagtailcache` кэширует только анонимные GET; авторизованные запросы не
читают и не пишут кэш (`wagtailcache/cache.py: FetchFromCacheMiddleware`),
поэтому анонимный кэш — версия с анонсом, подписчик получает полную версию
мимо кэша. Тест: `test_anonymous_cache_not_poisoned_by_subscriber`.

## Тесты

- `website/tests/test_paid_content.py` — обрыв, фолбэк без маркера, подписчик
  видит полное, аноним — нет, JSON-LD paywall, кэш, поиск.
- `website/tests/test_reader_registration.py` — регистрация читателя кодом.
- `website/tests/test_subscription_pages.py` — страница «Подписка», checkout,
  «Моя подписка», команда напоминаний.

## Что осталось на потом

- Подключение реального платёжного провайдера (после выбора по комиссиям):
  класс `PaymentProvider` + вебхук + автопродление по расписанию.
- Реальные cron-записи для `subscription_reminders` / `subscription_renewals`.
- При необходимости — фильтр «платные» в лентах (отдельный раздел не делаем).
