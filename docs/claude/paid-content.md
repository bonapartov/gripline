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

## Блок предложения у обрыва и бесплатный пробный доступ (30.12.2026)

Сделано по образцу tkart.it:

- **Градиентное затухание** открытой части: блоки статьи оборачиваются в
  `.gl-article-body` + `.gl-article-fade` (CSS-градиент в цвет фона), когда
  `article_paywall_locked=True`.
- **Два блока с раскрывающимися деталями** (по умолчанию свёрнуты:
  `<details>` без `open`, подпись из настроек), шаблон
  `website/templates/coderedcms/snippets/paywall_cta.html`:
  - «Бесплатно» — регистрация читателя (ссылка `accounts:reader_register` с
    `next` на статью); для зарегистрированных — остаток пробного доступа или
    «Пробный доступ использован»; для staff — пояснение, что это вид
    неподписанного читателя;
  - «Подписка» — цена (и зачёркнутая старая цена / бейдж скидки из «Акции»),
    кнопка оплаты (POST на `subscription_checkout` для авторизованных, для
    гостей — ссылка на страницу подписки), список «Что входит» и ссылка
    «Подробнее о подписке».
  - **Одинаковая высота карточек, кнопки на одном уровне**: обе карточки —
    `.gl-offer__card` с одинаковым порядком из 5 элементов (заголовок →
    подпись/цена → `.gl-offer__action` с кнопкой → `<details>` → нижняя
    ссылка/пустой .gl-offer__more--empty). В современных браузерах —
    `grid-template-rows: subgrid; grid-row: span 5` на карточке (общие строки
    сетки), фолбэк — flex-колонка и `margin-top: auto` у details. Кнопки
    `.gl-offer__btn` — flex с `min-height: 46px`, чтобы ссылка и button были
    одной высоты. Кнопка бесплатного блока по умолчанию — «Войти или
    зарегистрироваться» (ведёт на страницу входа/регистрации читателя).
- **Тексты блока предложения** вынесены в отдельную модель
  `PaywallOfferSettings` (админка: Подписка → **Тексты предложения**):
  `offer_heading`, `login_prompt`/`login_label`, `free_title`,
  `free_offer_subtitle`, `free_button`, `free_offer_bullets`,
  `free_trial_active_text` (подстановки `{remaining}`, `{total}`, `{until}`),
  `free_trial_used_text`, `staff_note`, `details_label`, `paid_badge`,
  `paid_title`, `paid_button`, `paid_offer_bullets`, `more_link_label`.
  Там же тексты страницы входа/регистрации читателя: `reader_auth_title`,
  `login_tab_label`/`register_tab_label`, `login_submit_label`,
  `register_submit_label`, `trial_bullets` (подстановки `{hours}`,
  `{articles}`), `trial_activate_text`, `trial_now_label`/`trial_later_label`,
  `newsletter_label`.
- **Акция** — отдельная модель `SubscriptionPromoSettings` (админка:
  Подписка → **Акция**): `old_price`, `discount_amount`, `discount_percent`.
  Поля перенесены из `SubscriptionSettings` миграцией `0123`.
  Расчёт — `website/services/pricing.py::get_subscription_price` (кладётся в
  контекст как `subscription_price`):
  - `discount_percent` → новая цена (сумма к оплате)
    `round(price × (100 − percent) / 100) ₽`, старая цена = базовая
    `SubscriptionSettings.price` (перечёркивается автоматически), подпись
    «Скидка N%»;
  - `discount_amount` → новая цена `max(0, price − amount) ₽`, старая = базовая
    (перечёркивается автоматически), а процент рассчитывается сам:
    `(price − final) / price × 100` с точностью до 0,1 (десятичная запятая),
    подпись «Скидка N%»;
  - если заполнены оба поля — приоритет у процента; скидка не ниже 0 ₽;
  - без скидки `old_price` показывается зачёркнутой старой ценой рядом с
    базовой (без подписи «Скидка»).
  Новая цена выводится крупно жёлтым, старая — мелко серым зачёркнутой в
  пейволл-CTA, на `/subscription/` и в блоке «Подписка» в ЛК. Оплата
  (`create_subscription_payment`, `mark_payment_failed_for_subscription`,
  письма о подписке) использует `final_price` акционной цены.
- **Пробный доступ** («3 статьи за 24 часа однократно»):
  - модель `website.models.FreeArticleRead` (user, article, created_at;
    уникальность user+article);
  - `website/services/subscriptions.py`: `free_trial_state(user)` и
    `try_free_read(user, article)` — окно 24 ч начинается с первого
    прочтения; повторное открытие той же статьи квоту не тратит; после
    окна или лимита доступ закрывается навсегда (повторно не выдаётся);
  - проверка в `ArticlePage.get_context()`: preview/подписчик — полный
    текст; зарегистрированный без подписки — через `try_free_read`;
    staff пробный доступ не расходует; иначе `article_paywall_locked=True`
    и в контекст кладётся `free_trial`.
  - настройки в `SubscriptionSettings` (админка): `free_trial_enabled`,
    `free_trial_articles` (по умолчанию 3), `free_trial_hours` (24).
- Тесты: `website/tests/test_paid_content.py` — два блока и затухание у
  анонима, 3 статьи за 24 ч, 4-я закрыта, повторное открытие прочитанной
  в окне, истечение окна, выключенный пробный доступ, свёрнутые details и
  равная высота, редактируемость текстов, отображение акции.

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
- `/accounts/register/reader/` — шаг 1: страница входа/регистрации читателя
  (`accounts/templates/accounts/reader_register.html`):
  - вкладки «Вход» и «Регистрация» (`?tab=login` открывает вход; после
    попытки входа с `source=reader` и ошибки `login_view` снова рендерит эту
    страницу с активной вкладкой «Вход» и введённым email);
  - условия пробного доступа списком (`trial_bullets` с `{hours}` /
    `{articles}` из `SubscriptionSettings`) — бесплатно, без карты, 24 ч /
    3 статьи, однократно;
  - обязательное согласие с Пользовательским соглашением и обработкой
    персональных данных (ссылки `/legal/terms/`, `/legal/privacy/`;
    без отметки код не отправляется), опциональное согласие на рассылку
    (`UserProfile.newsletter_opt_in`, галочка отмечена по умолчанию;
    снятый пользователем выбор сохраняется при ошибке формы);
  - переключатель пробного доступа «Сейчас» / «Позже»: «Сейчас» после
    подтверждения кода возвращает к `next` (статья, где стартует пробный
    доступ), «Позже» — в «Мою подписку» (доступ начнётся при первом чтении);
  - email → код на почту (`templates/emails/reader_code.html`).
- `/accounts/register/reader/confirm/` — шаг 2: код + пароль → создаётся
  `User` (username=email), `UserProfile.roles = ['reader']`,
  `email_verified=True`, `newsletter_opt_in` из сессии, вход и редирект на
  `next` (если выбрано «Сейчас») или на «Моя подписка».
- В `accounts/urls.py` имена `reader_register`, `reader_register_confirm`.
- **Шапка**: у читателя (`roles` содержит `reader`, без пилота/команды/организатора)
  вместо «Личный кабинет» — кнопка «Моя подписка» (`subscription_account`).
- **«Моя подписка»** (`/subscription/account/`):
  - тумблер рассылки (`UserProfile.newsletter_opt_in`, POST
    `action=set_newsletter`, сохраняет и перезагружает страницу с `#newsletter`);
  - кнопка «Отменить подписку» (`action=disable_auto_renew`) выключает
    автопродление, доступ сохраняется до `paid_until`; после отмены показывается
    «Подписана отменена...» и кнопка «Включить автопродление»;
  - `action=enable_auto_renew` возвращает автопродление.
- **Ссылка отписки в письмах** (`website/newsletter.py`):
  - подписанный токен (`signing.dumps`, salt `gripline-newsletter-unsubscribe`)
    без персональных данных в URL; страница
    `/subscription/unsubscribe/<token>/` (`newsletter_unsubscribe`, `@nocache_page`)
    показывает подтверждение по GET, отписывает по POST (чтобы сканеры ссылок
    не отписывали случайно), неверный токен — 400 «Ссылка недействительна»;
  - `templates/emails/base.html` и `templates/emails/_footer.txt` показывают
    ссылку «Отписаться от рассылки», если в контексте есть `unsubscribe_url`;
  - `subscription_email_context` передаёт `unsubscribe_url` для писем о подписке
    (напоминание, успешная оплата, ошибка списания). Для новых рассылок —
    добавить `unsubscribe_url` в контекст письма.
- **Блок «Подписка» в ЛК пилота, команды и организатора**
  (`website/templates/website/_subscription_cabinet_block.html`, подключается на
  обзоре в `accounts/profile.html`, `teams/dashboard.html`,
  `organizers/dashboard.html`): статус/срок подписки (или цена и кнопка
  «Оформить подписку»), ссылка «Моя подписка», а без активной подписки —
  состояние пробного доступа с **тумблером включения** (доступно/активен/
  использован). Данные дают `website/context_processors.py`:
  `user_subscription`, `user_subscription_active`, `user_free_trial`. Пробный
  доступ 24 ч / 3 платные статьи работает для любого авторизованного
  не-staff пользователя, включая пилотов, команды и организаторов (он не
  сбрасывается ролью).
  - Тумблер отправляет POST на `/subscription/trial/`
    (`subscription_trial_toggle`, `@nocache_page`):
    - `activate` — ставит `UserProfile.free_trial_started_at=now`, окно 24 ч
      стартует с этого момента (`free_trial_state`/`try_free_read` учитывают
      его наряду с первым `FreeArticleRead`; для читателей без поля всё
      работает по-старому — от первой прочитанной статьи);
    - `disable` — снимает активацию, только пока не прочитано ни одной платной
      статьи (`articles_read == 0`); после первого чтения пробный доступ
      расходуется и не сбрасывается;
    - при активной подписке или выключенном `free_trial_enabled` тумблер не
      показывается/не активируется; `next` проверяется на свой хост.

## Админка

Wagtail Admin → «Подписка» (`website/wagtail_hooks.py`, `SubscriptionGroup`):
- **Настройки** — `SubscriptionSettings` (singleton).
- **Подписчики** — список с email, статусом, `paid_until`, автопродлением,
  последним платежом/датой и последним уведомлением (успех/ошибка).
- **Платежи** — фильтры по статусу/провайдеру, действие «Отметить
  оплаченными (активировать подписку)».
- **Уведомления** — журнал отправок (тип, канал, статус, ошибка).
- **Тексты предложения** — `PaywallOfferSettings` (singleton): все тексты
  двух блоков у обрыва.
- **Акция** — `SubscriptionPromoSettings` (singleton): старая цена и скидка
  (сумма или процент).

## Демо-режим (30.12.2026)

Демо-аккаунты (`DemoSlot`: 10 слотов на пилота/команду/организатора) —
гибрид «можно смотреть и заполнять формы, но без сохранения и платного
контента»:

- `website/services/demo.py::is_demo_user(user)` — определяет демо-аккаунт
  по наличию `DemoSlot` (не по email/URL/флагу в форме);
- `demo/middleware.py::DemoReadOnlyMiddleware` (после `AuthenticationMiddleware`)
  блокирует любые небезопасные методы (POST/PUT/PATCH/DELETE) для демо-аккаунтов:
  обычный запрос возвращает 403/редирект с сообщением, AJAX — JSON 403;
- шаблон `website/_demo_readonly.html` (подключается в `base.html` при
  `demo_mode`): баннер «Демо-режим…», перехватывает POST-формы (включая
  программный `form.submit()`), `fetch`/`XMLHttpRequest` с небезопасными
  методами и показывает уведомление; поля форм при этом заполнять можно;
- платный контент закрыт: `ArticlePage.get_context` не разблокирует статью для
  демо даже при активной подписке/пробном доступе; `free_trial_state` и
  `try_free_read` не дают демо пробный доступ; в пейволле, `/subscription/`,
  «Моей подписке» и блоке «Подписка» в ЛК вместо кнопок — пометка про
  демо-режим (кнопка оплаты в пейволле disabled);
- `accounts.views.logout_view` освобождает `DemoSlot` сразу при выходе
  (`release_demo_slot`); чистить данные при выходе не нужно — в гибриде
  изменения не сохраняются, а ночной `reset_demo_accounts` остаётся
  страховкой/сбросом старых демо-данных. Если из демо-сессии войти в реальный
  аккаунт, слот старого демо-пользователя освобождается там же в middleware
  после успешного `login()`; неверный пароль даёт только «Неверный email или
  пароль», без сообщения про демо-режим.
- Страницы входа, выхода, восстановления пароля и social-auth
  (`AUTH_PATH_PREFIXES` в `website/services/demo.py`) не блокируются
  read-only middleware; на них не выводится демо-баннер/скрипт перехвата,
  чтобы демо-сессия не мешала войти в реальный аккаунт.
- Тесты: `website/tests/test_subscription_pages.py` (блокировка POST,
  страница подписки/баннер, освобождение слота при выходе),
  `website/tests/test_paid_content.py` (демо не читает платную статью даже с
  подпиской).

## Кэш

`wagtailcache` кэширует только анонимные GET; авторизованные запросы не
читают и не пишут кэш (`wagtailcache/cache.py: FetchFromCacheMiddleware`),
поэтому анонимный кэш — версия с анонсом, подписчик получает полную версию
мимо кэша. Тест: `test_anonymous_cache_not_poisoned_by_subscriber`.
Страница `/subscription/` отдаётся с `@nocache_page` (у неё разный контент
для гостя и авторизованного). Сохранение/удаление `SubscriptionSettings`,
`SubscriptionPromoSettings` и `PaywallOfferSettings` сбрасывает wagtailcache
(`website/signals.py`) — иначе после отмены акции аноним на закэшированной
странице статьи продолжает видеть старую скидку/цену. Тесты:
`test_subscription_settings_save_clears_wagtail_cache`,
`test_promo_change_clears_cached_article_page`.

## Тесты

- `website/tests/test_paid_content.py` — обрыв, фолбэк без маркера, подписчик
  видит полное, аноним — нет, JSON-LD paywall, кэш, поиск.
- `website/tests/test_reader_registration.py` — регистрация читателя кодом,
  вкладки «Вход»/«Регистрация», условия и согласия, переключатель «Сейчас»/
  «Позже», согласие на рассылку, вход через вкладку.
- `website/tests/test_subscription_pages.py` — страница «Подписка», checkout,
  «Моя подписка», команда напоминаний, тумблер рассылки, отмена подписки,
  ссылка отписки в письмах и на отдельной странице, «Моя подписка» в шапке
  читателя, блок «Подписка» в ЛК (пробный доступ и оформление).

## Что осталось на потом (статус на 31.12.2026)

Проверено по коду и проду; к вопросу вернуться позже.

### 1. Подключение платёжного провайдера

- Сейчас `get_provider()` всегда возвращает `ManualProvider` (`code="manual"`,
  `supports_recurring=False`). «Оформить подписку» создаёт
  `Payment(status="pending")`; админ в **Подписка → Платежи** нажимает
  «Отметить оплаченным» (`subscription_payment_mark_succeeded`), после чего
  `mark_payment_succeeded()` активирует подписку и отправляет письмо.
- На `/subscription/account/` у ожидающего платежа есть тестовая кнопка
  «Оплатить» (`POST action=emulate_pay`, сообщение «Оплата прошла (тестовый
  режим)»). Её нужно заменить на реальную оплату.
- Маршрут вебхука уже есть: `/subscription/webhook/<provider_code>/`
  (`subscription_webhook`); у `manual` `handle_webhook()` возвращает `None` →
  404.
- В `PaymentProvider` уже есть заглушки `create_payment()`,
  `charge_subscription()`, `cancel_subscription()`, `handle_webhook()`.
  Нужно выбрать провайдера (ЮKassa / CloudPayments / Т-Банк — после сравнения
  комиссий и условий) и реализовать: создание платежа, редирект/форму оплаты,
  проверку подписи/IP вебхука, идемпотентность по событию/`provider_payment_id`;
  `mark_payment_succeeded()` уже идемпотентен по статусу платежа.

### 2. Автопродление

- `process_due_renewals()` уже вызывает `charge_subscription()`, ловит ошибки,
  создаёт `Payment(status="canceled")` и отправляет письмо
  `subscription_payment_failed`; при `supports_recurring=False` возвращает `[]`.
- Команда `subscription_renewals` (`--dry-run` / без) уже есть; на проде в
  crontab root стоит ежедневно в 10:30 MSK (`subscription_reminders` — в 10:15).
  Пока она пишет, что провайдер с автоплатежами не подключён.
- После подключения провайдера: включить `supports_recurring=True`, проверить
  реальное рекуррентное списание и сохранение способа оплаты, ошибки/письмо;
  вызывать `cancel_subscription()` при отключении автопродления — сейчас
  «Отменить подписку» только ставит `auto_renew=False` и провайдера не вызывает.

### 3. Платные статьи и читатели

- На проде на 31.12.2026: **1 опубликованная статья с `is_paid=True`**
  (вероятно, тестовая), всего статей — 158. `SubscriptionSettings.enabled=True`,
  цена 4900 ₽, `free_trial_enabled=True` (24 ч / 3 материала),
  `reader_registration_enabled=False`.
- Пока `reader_registration_enabled=False` роль «Читатель» на входе скрыта,
  регистрация читателя закрыта, бесплатный блок у обрыва скрыт. Нужно накопить
  достаточно платных статей, затем включить переключатель в **Подписка →
  Настройки** и проверить цену/акцию, тексты предложения, иконку платной статьи
  и пробный доступ.

### 4. Мелочи и формальности

- Письма/уведомления о созданной заявке на оплату нет: на сайте показывается
  сообщение, письмо уходит уже после успешной оплаты.
- В админке нет ручного продления подписки без платежа и готового сценария
  возврата/отмены платежа (статусы `refunded`/`canceled` в модели есть;
  `PaymentAdmin` показывает только «Отметить оплаченным» для `pending`).
- Проверить юридические/платёжные формальности под выбранного провайдера:
  оферта подписки/автопродления, чеки, правила возврата.
- На проде остались тестовые следы: `Payment` — 3 `pending` и 1 `succeeded`,
  `Subscription` — 1; перед запуском проверить/почистить.
- Реальные cron-записи уже стоят (см. п. 2); пункт «добавить cron» из прежнего
  списка неактуален.
- При необходимости — фильтр «платные» в лентах (отдельный раздел не делаем).
