# SEO-аудит gripline.ru и план устранения ошибок

**Дата аудита:** 25.12.2026  
**Объект:** живой сайт https://gripline.ru + локальный репозиторий `/home/v/gripline`  
**Версия кода:** `1acba36` (+ незакоммиченные изменения рабочей копии, в аудите не учитывались как постоянные)  
**Статус:** аудит и план. 25.12.2026 внедрена часть P0 и базовые SEO-настройки в админке (коммит `09257e9`, деплой на production).

## 0. Что уже внедрено (25.12.2026)

- Исправлен контекст `/championships/` (`SeasonArchivePage.get_context`): страница больше не отдаёт title/canonical чемпионата; добавлены собственный H1 и fallback-описание.
- На главной появился H1 (hero-заголовок).
- `www.gripline.ru` → 301 на `https://gripline.ru/` (nginx).
- `noindex, follow` для `/accounts/*`, `/search/*`, `/ads/*`; у `/ads/` появились title/description/canonical/H1; `/weights-table/` и `/team-ratings/` отдают полноценные HTML-страницы с мета-тегами.
- Добавлена модель `SeoAdvancedSettings` (Wagtail admin → SEO → Настройки): название сайта, коды верификации Google/Яндекс/Дзен, `sameAs`, `robots.txt`, `llms.txt`, аварийный `noindex` сайта.
- `/robots.txt` и `/llms.txt` отдаются из админки; старый захардкоженный `robots.txt` CRX перехвачен. Коды Google/Дзена перенесены из шаблонов/urls в настройки миграцией; поле для кода Яндекса готово — код нужно вписать в админке.
- Бренд в `seo_meta` и `og:site_name` берётся из настроек (с fallback), а не из константы.
- `TrackIndexPage` получил fallback-описание; у команд без статистики описание больше не пустое.
- 25.12.2026 в админке заполнены `search_description` для `/event_calendar/` и `/rating-info/` (календарь и страница рейтинга), на production проверены meta description.
- Тесты: `website/tests/test_seo_advanced.py`, существующие `test_seo_meta.py` / `test_schema.py`; прогнаны тесты `website/tests` (790 passed, 1 skipped) и тесты остальных приложений (158 passed); `organizers/tests.py` упирается в переполненный `/tmp` (зависший `mysqld` из `/tmp/gigatool/mysql-test` держит ~3,9 ГБ удалённых файлов) — 6 ошибок `No space left on device`, не связано с кодом.

- 25.12.2026 дополнительно: `WebSite` JSON-LD на главной, бренд из настроек в `NewsArticle` (author/publisher), `alt`/размеры/lazy для изображений статей и команд, `IndexNow` (поля в админке, ключ `/<key>.txt`, сигнал `page_published`; ключ сгенерирован и отправка включена в production), расширенный `SportsEvent` (чемпионат в имени, организатор, адрес/geo, описание), PNG/ICO favicon. Выкачено (`c9a3967`).
- Проверено: `/news/` не использует серверную пагинацию (`?page=2` отдаёт тот же список), поэтому `canonical` на `/news/` корректен; self-canonical пагинации не требуется.
- Тесты после освобождения `/tmp`: все 982 собранных теста — 981 passed, 1 skipped (включая `organizers/tests.py` — 33 passed). PSI API вернул quota exceeded, поэтому замер Core Web Vitals не выполнен.

**Ещё не внедрено из плана:** код подтверждения Яндекса в админке (поле создано — нужно вписать код из Яндекс.Вебмастера), полный аудит Core Web Vitals (PSI недоступен по квоте).

---

## 1. Краткое резюме

Сайт технически в хорошем состоянии: HTTPS/HSTS, корректные 404, `robots.txt`, `sitemap.xml`
на 1618 URL без дублей, canonical и Open Graph на большинстве страниц, JSON-LD для пилотов,
команд, трасс, статей, этапов и хлебных крошек, gzip и кеширование статики. Базовые SEO-теги
для пилотов/команд/трасс уже сделаны и покрыты тестами.

Однако найдены ошибки, которые влияют на индексацию и сниппеты:

1. **`/championships/` отдаёт SEO-данные первого чемпионата** (title, canonical, meta) и не имеет
   H1. Причина — перезапись `page`/`self` в `SeasonArchivePage.get_context()`.
2. **На главной нет H1** (заголовок hero свёрстан как `<h2>`).
3. **`www.gripline.ru` отвечает 200**, а не 301 на основной домен — дубль хоста.
4. **Служебные страницы индексируются**: поиск, вход/регистрация, объявления; часть из них
   отдаётся без `<title>`, canonical и даже без полноценного `<html>` (фрагменты).
5. **Часть страниц без description/H1**, описания встречаются длиннее 160 символов, заголовки —
   длиннее 70–80; есть изображения без `alt`, `width/height` и `loading="lazy"`.
6. **Нет управления SEO-инструментами из админки**: коды верификации, `robots.txt`, `llms.txt`,
   IndexNow, часть брендовых строк и Schema.org захардкожены или отсутствуют.
7. **Не настроены IndexNow и верификация Яндекса**, `llms.txt` отдаёт 404.

План ниже разбит на этапы: сначала исправляем ошибки индексации (P0), затем выносим
инструменты в Wagtail-админку и закрываем SEO-ядро (P1), затем занимаемся контентом,
AI-выдачей, производительностью и мониторингом (P2).

---

## 2. Что проверено

- Живые URL: главная, `/news/`, статьи, `/matchast/`, чемпионаты и этапы, пилоты, команды,
  трассы, календарь, рейтинг, аналитика, поиск, аккаунты, объявления, служебные и несуществующие URL.
- HTTP-заголовки, редиректы, коды ответа, сжатие, кеширование, статика.
- `robots.txt`, `sitemap.xml` (1618 URL: чемпионаты — 773, пилоты — 575, новости — 113,
  команды — 103, матчасть — 42, остальное — 12; дублей нет, `lastmod` заполнен).
- `<title>`, `description`, `canonical`, `meta robots`, OG/Twitter, H1/H2, `lang`.
- JSON-LD: `SportsOrganization`, `NewsArticle`, `TechArticle`, `Person`, `SportsTeam`,
  `SportsActivityLocation`, `SportsEvent`, `BreadcrumbList`.
- Изображения: `alt`, `width/height`, `loading`, форматы, LCP-картинка hero.
- Код: `mysite/urls.py`, `mysite/settings/*`, `website/models/*`, `website/seo_meta.py`,
  `website/schema.py`, `website/sitemaps.py`, `website/views/*`, шаблоны, nginx-конфиг,
  существующая документация `docs/claude/seo.md` и тесты.

**Источники требований (проверены 25.12.2026):**

- Google Search Technical Requirements — https://developers.google.com/search/docs/essentials/technical
- Google: Optimizing your website for generative AI features on Google Search —
  https://developers.google.com/search/docs/appearance/ai-features
- Яндекс Вебмастер: поддержка IndexNow — https://yandex.ru/support/webmaster/ru/indexing-options/index-now
- Яндекс Вебмастер: директивы robots.txt, Sitemap — https://yandex.ru/support/webmaster/ru/robot-workings/sitemap
- Блог Яндекса для вебмастеров: изменения в обработке robots.txt —
  https://webmaster.yandex.ru/blog/izmeneniya-v-obrabotke-robots-txt
- Обзорные материалы по GEO/AEO и Алисе AI/Нейро (не официальная документация, использованы
  как ориентир): Habr, seyka.ru, fedotovseo.ru, neorank.ru.

---

## 3. Что уже работает хорошо

- **HTTPS:** HTTP → HTTPS 301, HSTS `max-age=31536000`, `SECURE_SSL_REDIRECT`,
  `SECURE_PROXY_SSL_HEADER`; `X-Content-Type-Options`, `Referrer-Policy`, CSP report-only.
- **robots.txt** доступен (200), содержит `Sitemap`; закрыты `/admin/` и `/django-admin/`.
- **sitemap.xml**: 1618 URL, без query-дублей и повторов; `lastmod` есть у всех; пилоты и
  команды подключены отдельными sitemap-классами; в sitemap только опубликованные и публичные.
- **Canonical** есть на главной, новостях, статьях, пилотах, командах, трассах, рейтинге
  (`?class=` обрабатывается), аналитике.
- **Open Graph / Twitter** выводятся; `og:image` по умолчанию 1200×630; пустой `twitter:site`
  не выводится.
- **JSON-LD** валиден и парсится на всех проверенных типах; `BreadcrumbList` есть на
  внутренних страницах; `NewsArticle`/`TechArticle` различаются; `SportsEvent` есть на этапах.
- **404** возвращает 404; трейлинг-слеш добавляется 301; `/balance` → 301 на главную.
- **Производительность:** gzip, HTTP/2, хешированные статики с `immutable` на год, HTML-кеш
  4 часа, hero-картинка с `fetchpriority="high"`, большинство изображений WebP и lazy на главной.
- **Существующие SEO-наработки:** динамические title/description для пилотов, команд, трасс,
  рейтингов, этапов и чемпионатов; тесты `website/tests/test_seo_meta.py`,
  `website/tests/test_schema.py`; документация `docs/claude/seo.md`.

> Примечание: `X-Robots-Tag: noindex, noodp, noarchive` у `sitemap.xml` — штатное поведение
> Django (`django.contrib.sitemaps.views`), **не ошибка**. Оно не мешает индексировать URL из
> sitemap, менять его не нужно.

---

## 4. Найденные ошибки

Приоритеты: **P0** — ломает индексацию/канонизацию или отдаёт поисковикам мусор;
**P1** — заметно влияет на сниппеты, качество данных, AI-выдачу; **P2** — улучшения.

### P0 — критические

#### P0-1. `/championships/` отдаёт SEO-данные чужой страницы и не имеет H1

**Где:** `website/models/pages.py:807–819` (`SeasonArchivePage.get_context`),
`website/templates/coderedcms/pages/season_archive_page.html`.

**Факт:** при запросе `https://gripline.ru/championships/`:
- `<title>` = «Зимний кубок Rotax Max 2025-2026 — Gripline»;
- `canonical` = `https://gripline.ru/championships/zimnii-kubok-rotax-max-2025-2026/`;
- H1 отсутствует;
- description = описание чемпионата (199 символов).

**Причина:** `context.update(active_champ.get_context(request))` затирает ключи `page` и `self`,
которые Wagtail кладёт в контекст, объектом `ChampionshipPage`. Шаблон `season_archive_page.html`
собственного H1 не содержит.

**Последствия:** раздел «Чемпионаты» фактически канонизируется на первый чемпионат, поисковик
не видит уникальной страницы-хаба, возможны дубли и неверные сниппеты.

**Исправление:**
- Не обновлять контекст целиком: брать только нужные ключи (`championships`, `active_champ`,
  `events_list` и т. п.) или сохранять/возвращать `page` и `self` после `update`.
- Добавить в `season_archive_page.html` один `<h1>` (например, «Чемпионаты и результаты»),
  визуально в стиле страницы.
- Задать странице уникальные `seo_title`/`seo_description` в админке (вкладка «Продвижение»)
  или через `seo_description` с безопасным fallback.
- Проверить `canonical` = `https://gripline.ru/championships/`.
- Добавить тест: `/championships/` → title не от чемпионата, canonical на себя, ровно один H1.

#### P0-2. На главной странице нет H1

**Где:** `website/templates/coderedcms/pages/home_page.html:402` — `<h2 class="hero-title">`.

**Факт:** на `https://gripline.ru/` H1 = 0, H2 = 5.

**Исправление:** сделать главный заголовок страницы `<h1>` (сохранив класс и стили), например
«Gripline — рейтинг и статистика картинга» или заголовок ближайшего мероприятия. Если hero
должен остаться названием этапа, добавить отдельный H1 в первом экране/шапке страницы.
H1 — один на страницу, остальные заголовки — H2–H3.

#### P0-3. `www.gripline.ru` отдаёт 200 — дубль домена

**Где:** `deploy/nginx/gripline.conf` — один `server` с `server_name gripline.ru www.gripline.ru;`.

**Факт:** `https://www.gripline.ru/` → 200 (canonical внутри на `https://gripline.ru/`);
`http://www.gripline.ru/` → 301 на `https://www.gripline.ru/`. Получается цепочка и лишний хост.

**Исправление:** добавить отдельный server-блок для `www.gripline.ru` с 301 на
`https://gripline.ru$request_uri` (сертификат уже покрывает оба имени). Проверить:
`curl -I https://www.gripline.ru/` → 301, Location `https://gripline.ru/`.

#### P0-4. Служебные страницы индексируются; часть отдаётся без `<head>` и мета-тегов

**Факт (проверено на живом сайте):**

| URL | Код | Что не так |
|---|---|---|
| `/search/?query=kart` | 200 | есть title и H1, но нет `canonical` и `noindex` |
| `/accounts/login/` | 200 | нет title, description, canonical, `noindex` |
| `/accounts/register/` | 200 | нет title, description, canonical, `noindex` |
| `/ads/` | 200 | нет title, description, canonical, H1; шаблон `templates/website/ads_list.html` наследует `coderedcms/pages/web_page.html`, но рендерится Django-view без Wagtail-страницы |
| `/ads/<id>/` | 200 | аналогично; UGC-объявления |
| `/weights-table/` | 200 | отдаётся фрагмент `snippets/weights_table.html` без `<html>`, `<head>`, title, canonical |
| `/team-ratings/` | 200 | отдаётся фрагмент `snippets/team_ratings.html` без `<html>`, `<head>`, title, canonical (H1 внутри есть) |

**Где:**
- `website/views/staff.py:160` (`ads_list`), `website/views/staff.py:190` (`ads_detail`) — не передают `seo`.
- `templates/website/ads_list.html:1`, `ads_detail.html` — наследуют Wagtail-шаблон без `self`.
- `website/views/stats.py:527` (`weights_table_view`) и `website/views/stats.py:979`
  (`team_ratings_view`) — возвращают сниппеты как полноценные страницы.
- `website/views/stats.py` для `/compare/`, `/matrix/`, `/weather-impact/` уже передаёт
  `analytics_seo` — их мета в порядке.

**Исправление:**
- Для `/search/`, `/accounts/login/`, `/accounts/register/` — `meta robots="noindex, follow"`
  (лучше через общий контекст/шаблон), при этом **не закрывать их в `robots.txt`**, иначе
  поисковик не увидит `noindex` (URL может остаться в индексе). После удаления из индекса
  можно обсудить `Disallow` для экономии краулингового бюджета.
- Для `/weights-table/` и `/team-ratings/` — сделать полноценные страницы: базовый шаблон +
  `seo`-контекст (title/description/canonical) + H1; либо, если это внутренние страницы,
  отдавать `noindex` и убрать из внешних ссылок. Вариант с фрагментом без `<html>` недопустим.
- Для объявлений: полноценный `seo`-контекст (title, description, canonical), H1;
  для списка — `noindex, follow` или индексируемая страница с уникальным title; для
  `create/edit/delete/responses` — `noindex, nofollow`; ссылки пользователей — `rel="nofollow ugc"`.
- Добавить тесты на наличие `<title>`, canonical и `noindex` у служебных страниц.

#### P0-5. Нет Yandex-верификации; коды верификации и часть бренда захардкожены

**Факт:**
- В `<head>` есть только `google-site-verification` (`templates/coderedcms/pages/base.html:34`).
- `yandex-verification` не найден.
- Подтверждение Дзена захардкожено в `mysite/urls.py:27–36` (meta-ответ по фиксированному URL).
- `BRAND = "Gripline"` в `website/seo_meta.py:18`; `og:site_name` = Gripline в
  `website/templates/includes/seo_meta.html`; fallback-автор «Gripline» в `website/models/pages.py:150+`.
- `robots.txt` отдаётся шаблоном CRX (`coderedcms/templates/robots.txt`), а не из админки;
  в нём три дублирующихся блока `User-agent: *`.
- `llms.txt` → 404; IndexNow не настроен.

**Исправление:** вынести в настройки Wagtail (см. раздел 5) и добавить верификацию Яндекса
(мета-тег или DNS-запись). Это одновременно закрывает P0 (верификация Яндекса) и требование
«не хардкодим».

---

### P1 — высокий приоритет

#### P1-1. Пустые/слабые/слишком длинные title и description

Проверено на живом сайте:

| Страница | Проблема |
|---|---|
| `/event_calendar/` | description пустой; title 20 символов |
| `/rating-info/` | description пустой |
| `/trassy/` | title = description = 40 символов, дублируются |
| `/teams/prima-racing/` | description 31 символ |
| `/news/` | title 80 символов (может обрезаться); description 188 |
| `/championships/zimnii-kubok-rotax-max-2025-2026/` | description 199 |
| `/news/2025-god-senny/` | description 203, начинается с пробела/перевода строки |
| `/championships/` | description чемпионата из-за P0-1 |

**Исправление:**
- Заполнить пустые описания ключевых страниц в админке (вкладка «Продвижение» у Wagtail-страниц;
  для не-Wagtail — через `seo`-контекст).
- В авто-генерации описаний (`website/seo_meta.py`): нормализовать пробелы (`" ".join(text.split())`),
  обрезать по границе слова до ~155–160 символов, не добавлять пустые хвосты.
- В шаблонах title держать ~50–65 символов, описание ~120–160; не дублировать title в description.
- Проверять длину в админке (helper/валидатор) и в тестах.

#### P1-2. Изображения: alt, размеры, lazy

**Факт:**
- `/teams/snc-racing-academy/` — 3 изображения без `alt`; `/news/2025-god-senny/` — 2;
  `/matchast/klassy-rotaks-maks-kto-gde-edet/` — 1.
- На статьях/пилотах/командах почти нет `width`/`height` (например, 1 из 9 на статье,
  1 из 8 на пилоте, 1 из 2 у команды) — риск CLS.
- `loading="lazy"` на статьях/пилотах/командах отсутствует (0 из 9, 0 из 8, 0 из 4);
  на главной — 20 из 23.
- Hero-картинка главной: `alt=""` — для декоративного фона допустимо, но `width`/`height`
  и `fetchpriority="high"` уже есть (хорошо).

**Исправление:** в шаблонах выводить `alt` из данных (для контентных изображений),
`width`/`height` через `wagtailimages` (или явные размеры), `loading="lazy"` для изображений
ниже первого экрана, `fetchpriority="high"` только для LCP. Проверить `alt` у логотипов команд,
фото пилотов, обложек статей. Для декоративных — `alt=""` осознанно.

#### P1-3. Пагинация: `?page=2` канонизируется на первую страницу

**Факт:** `https://gripline.ru/news/?page=2` → `canonical` = `https://gripline.ru/news/`.

**Почему плохо:** Google не рекомендует canonical со страницы 2+ на первую — это скрывает
глубинные материалы. Для пагинации нужен self-canonical (или `noindex, follow`, но
self-canonical предпочтительнее).

**Исправление:** в `seo_canonical_url`/`seo_meta` учитывать `page` для индексируемых листингов
(само-каноникал `?page=N` при `N > 1`) или отдавать `noindex, follow`. Проверить также
фильтры (`?classifier=...`) — сейчас canonical на `/news/`, это допустимо как facet-canonical,
но нужно осознанное решение.

#### P1-4. Schema.org: неполные/неточные данные

- **`SportsEvent` (этапы):** `name` = «1 этап» (без чемпионата), нет `description`, `image`,
  `organizer`, `location.address`/`geo`, `sport`. На разных кубках этапы с одинаковым
  «1 этап» неразличимы. Добавить чемпионат в `name`/`description`, организатора из данных,
  адрес/координаты трассы (они уже есть в `Track`), изображение.
- **`NewsArticle`/`TechArticle`:** `description` с ведущим переводом строки; `author` —
  Organization, если не заполнен `author_display`. Для E-E-A-T заполнять `author_display`
  и выводить Person (только реальные авторы). Проверить наличие `publisher` с логотипом.
- **`SportsOrganization`:** `@context` = `http://schema.org` — нормализовать на `https://`
  (не критично, но лучше единообразно); `sameAs` только Telegram и VK — добавить
  подтверждённые профили; логотип сейчас SVG — проверить в Rich Results Test и при
  необходимости добавить PNG/WebP 112×112+ (особенно для Organization).
- **`Person`:** у части пилотов нет `image` (нормально, если фото нет); можно добавить
  `jobTitle`, `knowsAbout`, `memberOf` только из реальных данных.
- **`WebSite`:** на главной нет `WebSite` (name, url, alternateName). `SearchAction`
  добавлять только если страница поиска индексируема; при `noindex` на `/search/` лучше
  ограничиться `WebSite` без `SearchAction`.

#### P1-5. `robots.txt` и индексация служебных разделов

- Три блока `User-agent: *` (шаблон CRX) — объединить в один.
- Нет `Clean-param` для Яндекс.Вебмастера (UTM/рекламные метки) — добавить в админке
  (например, `Clean-param: utm_source&utm_medium&utm_campaign&utm_term&utm_content&yclid&gclid`),
  проверить синтаксис по документации Яндекса.
- Нет явных правил для `/search/`, `/accounts/`, `/ads/create/` и т. п. Но помнить:
  `Disallow` не удаляет из индекса; для удаления — `noindex` + доступ для обхода.
- Для AI-ботов сейчас `User-agent: * Allow: /` — они не заблокированы (это хорошо, если
  хотим попадать в AI-ответы). Зафиксировать политику в админке (явный allow-list или
  комментарий), не блокировать Googlebot/YandexBot и AI-краулеры без решения владельца.

#### P1-6. `llms.txt` и IndexNow отсутствуют

- `/llms.txt` → 404. Для Google Search `llms.txt` не используется (официально указано в
  гайде по generative AI), для Яндекса не является обязательным; может быть полезен
  ChatGPT/Perplexity/Claude и другим AI-клиентам. Делать опционально, управляемо из админки.
- IndexNow не настроен. Яндекс официально поддерживает IndexNow: ключ, отправка новых/
  изменённых/удалённых URL, без гарантии индексации. Добавить: ключ в админке, файл ключа,
  отправка при публикации/изменении Wagtail-страниц, пилотов, команд, этапов; журнал отправок.
  Для Google IndexNow не работает — там Search Console, sitemap, проверка URL.

#### P1-7. Favicon и мелочи `<head>`

- `<link rel="icon" type="image/webp" href="...svg">` — тип `image/webp` не соответствует
  `.svg`; `apple-touch-icon` в SVG не поддерживается iOS. Добавить PNG/ICO (16/32/180/192/512)
  и корректные `type`/`sizes`.
- `lang="ru-ru"` — валидно, но компактнее `ru`/`ru-RU`; не критично.
- `twitter:site` не выводится, пока не заполнен в «Настройки → SEO» — ок.

---

### P2 — средний/низкий приоритет и развитие

- **Контент/E-E-A-T:** заполнить авторов (`author_display`), добавить редакционную политику,
  «О проекте», контакты, источники и даты обновления; у статей — видимую дату обновления.
- **AI-выдача:** прямые ответы в первом абзаце, чёткие H2/H3, списки/таблицы фактов, FAQ
  там, где он реально нужен, единые сущности (Gripline, классы, трассы), ссылки на
  первоисточники; проверить доступ AI-ботов; мониторить Generative AI report в GSC и
  «Алису AI»/Нейро в Яндексе (через органику).
- **Производительность:** измерить Core Web Vitals (PageSpeed Insights/CrUX/Метрика),
  INP ≤ 200 мс; 8 CSS и 9 JS файлов — проверить критические стили и `defer`; шрифты/иконки
  (Font Awesome) — subset/preload; изображения — AVIF/WebP и размеры.
- **Мониторинг:** Яндекс.Вебмастер (индексация, ошибки, переобход, sitemap, Clean-param),
  Google Search Console (Page Indexing, URL Inspection, Generative AI performance),
  проверка 404/5xx, битых ссылок, дублей title/description, Rich Results Test.
- **Редиректы:** использовать штатные Wagtail Redirects (модуль уже подключён:
  `wagtail.contrib.redirects`), вести журнал 404 → 301; импорт старых URL.
- **Sitemap:** после появления `noindex` исключать такие страницы из sitemap; следить,
  чтобы в sitemap не попадали 301/404/noindex; при росте >50k URL — sitemap index.
- **`/drivers/`** отдаёт 403 — проверить, задумано ли это (если публичный список — 403
  мешает; если это API/закрытый маршрут — оставить и не индексировать).
- **Мобильная выдача/локальный бизнес:** для трасс уже есть `SportsActivityLocation`;
  можно добавить `Organization` с контактами и `sameAs` (только реальные данные).

---

## 5. Требования поисковиков и AI-выдачи на декабрь 2026

### 5.1. Google Search

Официальные технические требования (Search Essentials):
1. Googlebot не заблокирован.
2. Страница отвечает HTTP 200.
3. Есть индексируемый контент.

Дополнительно: `noindex` (и доступ для обхода) — способ исключить страницу из индекса;
`robots.txt` запрещает обход, но URL может остаться в выдаче. Sitemap и внутренние ссылки
помогают обнаружению; sitemap не гарантирует индексацию. Структурированные данные не
обязательны для базовой индексации, но помогают rich results и пониманию сущностей.
Качество, актуальность, E-E-A-T, mobile/page experience, отсутствие спама — базовые факторы.

### 5.2. Google и генеративный поиск (AI Overviews / AI Mode)

Официальный гайд Google (обновление 2026):
- Генеративные ответы строятся на **обычном поисковом индексе** (RAG + query fan-out);
  специальной разметки/файлов для AI-выдачи не требуется.
- **`llms.txt` и «специальная AI-разметка» Google Search игнорируются** — создавать их
  можно для других систем, но на Google это не влияет.
- Страница должна быть **проиндексирована и доступна для сниппета**, сайт — включён в
  показ в generative AI features в Search Console.
- Google не требует «дробить» контент на куски, переписывать текст под AI или искать
  «неаутентичные упоминания». Работают те же принципы: уникальный экспертный контент,
  точность и свежесть, понятная структура, качественные изображения/видео, техническая
  доступность, page experience.
- Структурированные данные — часть общего SEO; специального Schema.org для AI нет.
- Измерение: Search Console → Generative AI performance report (AI Overviews/AI Mode),
  Insights, сравнение периодов; в аналитике — сегментация трафика из AI-функций.
- Контроль: настройки Google по использованию контента в generative AI; `Google-Extended`
  управляет использованием контента для обучения/генеративных продуктов Google (не
  путать с Googlebot; для показа в AI Overviews нужен доступ Googlebot).

**Вывод для gripline.ru:** не тратить ресурс на «GEO-хаки»; закрыть P0/P1 (индексация,
canonical, мета, schema, скорость, контент), добавить свежесть/авторство и следить за
GSC. `llms.txt` — опционально для не-Google AI-клиентов.

### 5.3. Яндекс

- **Вебмастер:** подтвердить сайт (сейчас нет `yandex-verification`), добавить sitemap,
  следить за индексацией, ошибками, переобходом, региональностью, ИКС и качеством.
- **robots.txt:** директивы `User-agent`, `Disallow`, `Allow`, `Sitemap`; пустая директива
  `Allow` больше не трактуется как запрет (официальный блог Яндекса). Несколько секций
  `User-agent: *` лучше объединить. `Clean-param` — для рекламных/UTM-меток (проверять
  синтаксис в документации Яндекса).
- **Sitemap:** указывать в `robots.txt`; поддерживать актуальный `lastmod`; не включать
  404/301/noindex.
- **IndexNow:** Яндекс официально поддерживает протокол; ключ + GET/POST
  `https://yandex.com/indexnow`; отправлять только новые/изменённые/удалённые URL;
  индексация не гарантируется. Для массового обхода — sitemap/переобход в Вебмастере.
- **Алиса AI (ранее Нейро):** по публичным обзорам и практике, ответы опираются на
  органическую выдачу/индекс Яндекса; отдельного обязательного файла или разметки нет.
  Проверить, что AI-краулеры Яндекса не заблокированы (сейчас общий `Allow: /` их не
  блокирует), а страницы входят в органику по целевым запросам.
- **Качество:** уникальный контент, польза, отсутствие переспама, скорость, мобильная
  версия, HTTPS, корректные дубли/canonical, работающие ссылки.

### 5.4. ИИ-выдача (GEO/AEO) — практический чек-лист

Это не отдельная официальная разметка, а надстройка над SEO:
- Доступ: страницы в индексе, AI-боты не заблокированы, нет login-wall для публичного контента.
- Структура ответа: прямой ответ в начале, H2/H3, списки/таблицы, FAQ по реальным вопросам.
- Доверие: автор, дата публикации/обновления, источники, контакты, редакционная политика,
  единые сущности (Organization, Person, SportsTeam, SportsEvent, Place).
- Согласованность: Schema.org описывает то же, что видно на странице; не выдумывать данные.
- Мониторинг: GSC Generative AI performance, запросы бренда в Алисе AI/Нейро, цитирования
  в ChatGPT/Perplexity (вручную/сторонние сервисы), UTM/реферальный трафик.
- `llms.txt`: не стандарт Google/Яндекса; полезен части не-Google AI-систем. Держать
  управляемым из админки, не блокировать индексацию.

---

## 6. План устранения

### Этап 0 — критические исправления (P0), 1–2 дня

| # | Задача | Где | Критерий приёмки |
|---|---|---|---|
| 0.1 | Исправить контекст `/championships/`, вернуть `page`/`self`, добавить H1 и уникальные meta | `website/models/pages.py:807–819`, `season_archive_page.html` | `/championships/` — свой title/description/canonical, 1 H1; тест |
| 0.2 | H1 на главной | `website/templates/coderedcms/pages/home_page.html:402` | ровно 1 H1 на `/`, визуально не меняется |
| 0.3 | 301 с `www` на apex | `deploy/nginx/gripline.conf` | `https://www.gripline.ru/` → 301 `https://gripline.ru/` |
| 0.4 | `noindex` для `/search/`, `/accounts/login/`, `/accounts/register/`; полноценные страницы/мета для `/ads/`, `/weights-table/`, `/team-ratings/` | views + шаблоны | нет 200-фрагментов без `<head>`; у служебных — `noindex`; title/canonical/H1 у публичных |
| 0.5 | Верификация Яндекса + вынести Google/Zen-коды в настройки (начало админки) | `base.html`, `mysite/urls.py`, новая модель настроек | `yandex-verification` в `<head>`, коды меняются в админке |
| 0.6 | `robots.txt` через админку, объединить `User-agent: *`, добавить `Clean-param` и правила | новая настройка + view | `/robots.txt` читает БД, валиден, есть Sitemap |
| 0.7 | Проверить `/drivers/` 403 и назначение раздела | `website/urls.py` | решение зафиксировано (публичный/закрытый) |

### Этап 1 — SEO-ядро и админка (P1), 3–5 дней

| # | Задача | Критерий приёмки |
|---|---|---|
| 1.1 | Модель `SeoAdvancedSettings` (Wagtail `BaseSiteSetting`): `site_name`/`brand`, `verification_google`, `verification_yandex`, `verification_other`, `organization_same_as`, `default_title_template`, `default_description`, переключатели Schema.org, `noindex_staging` | настройки доступны в админке, меняются без деплоя, кеш сбрасывается |
| 1.2 | `RobotsSettings` + `LlmsSettings` + `IndexNowSettings` (ключ, вкл/выкл, журнал) | раздел «SEO» в админке: robots, llms, IndexNow, верификация, Schema |
| 1.3 | `SeoNoindexMixin`/поле `seo_noindex` для Wagtail-страниц + вывод meta robots + исключение из sitemap | редактор может закрыть страницу от индексации без разработчика |
| 1.4 | Привести `robots.txt` и `sitemap.xml` в соответствие: noindex-страницы не в sitemap, правила для служебных разделов, Clean-param | проверка:`sitemap` не содержит noindex; `robots` валиден |
| 1.5 | Само-каноникал пагинации (`?page=N`) | `/news/?page=2` canonical на `?page=2` (или noindex,follow) |
| 1.6 | Нормализация auto-title/description (пробелы, длина), заполнить пустые описания ключевых страниц в админке | `/event_calendar/`, `/rating-info/`, `/trassy/`, `/teams/prima-racing/` — осмысленные meta; длина в норме |
| 1.7 | Alt/width/height/lazy для изображений | нет контентных `<img>` без alt; размеры у изображений; lazy ниже первого экрана |
| 1.8 | Schema.org: `SportsEvent` (чемпионат, организатор, адрес/geo, image), `NewsArticle` (author Person, publisher), `WebSite` на главной, `SportsOrganization` (sameAs/logo) | Rich Results Test/валидатор без ошибок; данные совпадают с видимыми |
| 1.9 | Favicon PNG/ICO, исправить `type`/`sizes`, `lang` | корректные иконки, нет ошибок в консоли/валидаторе |
| 1.10 | Убрать оставшиеся хардкоды бренда (`BRAND`, `og:site_name`, fallback-автор, `balance_webapp_dict`) | значения берутся из `SeoAdvancedSettings` |

### Этап 2 — контент, AI, производительность, мониторинг (P2), 1–2 недели

| # | Задача | Критерий приёмки |
|---|---|---|
| 2.1 | E-E-A-T: авторы статей (`author_display`), редакционная политика, «О проекте», контакты, источники, даты обновления | у ключевых статей есть автор и дата; страницы доверия доступны |
| 2.2 | AI-выдача: ответ в первом абзаце, FAQ/списки по реальным вопросам, `llms.txt` из админки, проверка AI-ботов | `llms.txt` 200 и управляется в админке; AI-боты не заблокированы; GSC Generative AI report настроен |
| 2.3 | IndexNow: автоотправка при публикации/изменении/удалении, журнал | событие публикации отправляет URL в IndexNow; журнал виден в админке |
| 2.4 | Производительность: CWV/PSI, INP ≤ 200 мс, defer/критический CSS, оптимизация изображений | отчёт PSI/CrUX до/после; регрессий нет |
| 2.5 | Мониторинг: GSC + Яндекс.Вебмастер (sitemap, переобход, ошибки), 404/5xx, битые ссылки, дубли meta | ежемесячный отчёт; алерты на 5xx/404-рост |
| 2.6 | Sitemap/redirects: аудит 301/404, импорт старых URL в Wagtail Redirects, sitemap index при росте | нет цепочек редиректов; 404-журнал обрабатывается |
| 2.7 | Финальная проверка: переобход ключевых URL в Вебмастере/GSC, проверка сниппетов | ключевые страницы в индексе с корректными title/description |

---

## 7. Что выносим в админку (архитектура «не хардкодим»)

**Уже есть в проекте:**
- `wagtail-seo` `SeoSettings` — OG/Twitter, изображение по умолчанию, организация
  (`struct_org_type/name/logo/image/phone/address/geo/extra_json`), переключатель `struct_meta`.
- Вкладка «Продвижение» у Wagtail-страниц: search title, description, canonical URL, OG image.
- Wagtail Redirects (`wagtail.contrib.redirects`) — уже подключены.
- `sitemap.xml` — динамический (Wagtail pages + DriverSitemap + TeamSitemap).

**Добавить/расширить:**

1. **`SeoAdvancedSettings` (BaseSiteSetting, раздел «Настройки → SEO»):**
   - `site_name`/`brand_name` (заменяет `BRAND` и `og:site_name`);
   - `verification_google`, `verification_yandex`, `verification_other` (JSON/пары key-value);
   - `organization_same_as` (список ссылок), `organization_logo_png` (если нужен отдельный
     raster-логотип для Organization), `publisher_name/url`;
   - `default_title_template`, `default_description`, `default_og_image` (если не хватает
     возможностей wagtail-seo);
   - переключатели Schema.org: `schema_organization`, `schema_website`, `schema_articles`,
     `schema_events`, `schema_breadcrumbs`;
   - `noindex_staging` (закрыть весь сайт от индексации на тестовом окружении);
   - `canonical_base_url`.
   Реализация: `BaseSiteSetting`, `register_setting`, панели Wagtail, `for_site(site)`,
   кеш и сброс через сигналы.

2. **`RobotsSettings` (BaseSiteSetting):**
   - `content` (Textarea) + автогенерация шаблона (User-agent, Disallow/Allow, Sitemap);
   - валидация: предупреждать о `Disallow: /`, требовать строку `Sitemap`, проверять
     абсолютный URL; предпросмотр;
   - маршрут `/robots.txt` читает настройку (переопределяет CRX-view), `text/plain`,
     кеш 1 час, сброс кеша при сохранении.

3. **`LlmsSettings` (BaseSiteSetting):**
   - `enabled`, `content` (Markdown/Textarea);
   - авто-блок с описанием сайта и ключевыми разделами (главная, новости, матчасть,
     календарь, рейтинг, трассы, команды) + ручные приоритетные ссылки;
   - маршрут `/llms.txt`, `text/plain`; помнить: Google Search его игнорирует, Яндекс
     не требует; использовать для других AI-клиентов.

4. **`IndexNowSettings` + `IndexNowLog`:**
   - `enabled`, `key` (генерировать/вводить), `host`;
   - ключ отдаётся по `/<key>.txt` из настроек (не хардкодить файл);
   - сигналы `post_save`/публикация для Wagtail-страниц и сохранение Driver/Team/Stage;
   - ручная кнопка «Отправить URL в IndexNow» в админке и журнал ответов;
   - не отправлять на каждом черновике — только publish/изменение опубликованного.

5. **`SeoNoindexMixin` / поле `seo_noindex`:**
   - добавить в базовую модель страниц или миксин, панель «Продвижение»;
   - шаблон `wagtailseo/meta.html` (проектная копия) выводит
     `<meta name="robots" content="noindex, follow">` при включённом флаге;
   - sitemap исключает такие страницы; для не-Wagtail страниц — helper в `seo`-контексте.

6. **Верификация и бренд:**
   - убрать `google-site-verification` из `templates/coderedcms/pages/base.html:34`;
   - убрать Zen-код из `mysite/urls.py:27–36` (или брать из настроек; маршрут оставить
     только при заданном коде);
   - `og:site_name` в `includes/seo_meta.html` — из настроек;
   - fallback-автор `Gripline` в `pages.py` — из настроек.

7. **Переиспользование Wagtail Redirects:**
   - не писать свою модель редиректов; использовать штатный раздел «Настройки → Редиректы»;
   - добавить management command импорта/экспорта CSV и отчёт по 404 (P2).

8. **Дашборд «SEO» (P2, опционально):**
   - статус robots/sitemap/IndexNow, число URL в sitemap, последняя верификация,
     предупреждения (пустые description, длинные title, noindex-страницы в sitemap);
   - не обязателен для этапа 0–1.

**Требования к реализации:** миграции с бэкапом БД (по `CLAUDE.md` — перед изменением
production-БД отдельная резервная копия), тесты pytest на модели/вью/шаблоны, сброс
Wagtail-кеша при сохранении настроек, права доступа (администратор/редактор),
без HTML-инъекций в `robots.txt`/`llms.txt` (только `text/plain`).

---

## 8. Проверка результата (чек-лист после исправлений)

```bash
# 1. Каноникал и H1 /championships/
curl -s https://gripline.ru/championships/ | grep -E '<title>|canonical|<h1'
# ожидание: title страницы чемпионатов, canonical на /championships/, 1 H1

# 2. Главная: H1
curl -s https://gripline.ru/ | grep -c '<h1'
# ожидание: 1

# 3. www → apex
curl -I https://www.gripline.ru/
# ожидание: 301 Location: https://gripline.ru/

# 4. Служебные страницы
curl -s https://gripline.ru/search/ | grep -i 'meta name="robots"'
# ожидание: noindex, follow

# 5. robots.txt и llms.txt
curl -s https://gripline.ru/robots.txt
curl -sI https://gripline.ru/llms.txt

# 6. sitemap без noindex/404
curl -s https://gripline.ru/sitemap.xml | grep -c '<loc>'

# 7. Тесты
cd /home/v/gripline && venv/bin/pytest --no-cov -p no:cacheprovider website/tests/test_seo_meta.py website/tests/test_schema.py
```

Дополнительно вручную:
- Google Rich Results Test / Schema Markup Validator — главная, статья, этап, пилот, команда, трасса.
- Google Search Console: проверка URL, Page Indexing, Generative AI performance report.
- Яндекс.Вебмастер: индексация, переобход, sitemap, ошибки, Clean-param.
- PageSpeed Insights / CrUX: LCP, INP, CLS на мобильных и десктопе.
- Проверка сниппетов по брендовым и целевым запросам.

---

## 9. Ограничения и риски

- `robots.txt` не удаляет страницы из индекса — для исключения нужен `noindex` и доступ
  для обхода; после удаления из индекса можно закрыть обход.
- `llms.txt` не влияет на Google Search (официально) и не является обязательным для Яндекса;
  не ожидать от него роста позиций.
- `X-Robots-Tag: noindex` у sitemap — штатное поведение Django; не трогать.
- 301 с `www` — изменение nginx; нужен действующий сертификат на оба имени (сейчас есть).
- Изменения моделей требуют миграций и бэкапа production-БД; выкатывать по правилам
  `CLAUDE.md` (бэкап → миграция → проверка).
- В рабочей копии есть незакоммиченные изменения других задач (`pages_extra.py`,
  `event_calendar_page.html`, скрипты `karting_calendar/*`); при реализации плана не
  смешивать их с SEO-коммитами.
