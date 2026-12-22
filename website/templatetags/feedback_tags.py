"""Виджет «Обратная связь» — плавающая кнопка и окно со ссылками в бота.

{% feedback_widget %} подключён в базовом шаблоне сайта (templates/coderedcms/pages/base.html).
Пункты окна — активные категории из админки («Обратная связь» → «Категории и шаги»)
с кодом deep link; порядок, названия и подсказки правятся там же. Контекст страницы
(этап/пилот/трасса) подставляется только в категории, у которых есть шаг с
«пропускать, если обращение пришло по ссылке с объектом» (по умолчанию — «Ошибка в данных»).

Не выводится, если бот выключен, не задан юзернейм или нет подходящих категорий.
"""
from django import template
from django.core.cache import cache

from website.feedback import sources


register = template.Library()

CACHE_KEY = 'feedback_widget_config_v3'
CACHE_TTL = 60  # сек; страницы дополнительно кэширует wagtailcache — после правок нужен clear_wagtail_cache


def _config():
    """Конфигурация виджета: каналы связи, форма на сайте и Telegram-пункты.
    Возвращает None, если виджет показывать нельзя."""
    cached = cache.get(CACHE_KEY)
    if cached is not None:
        return cached or None
    from website.mail import admin_notify_email
    from website.models import FeedbackBotSettings
    from website.models import FeedbackCategory
    from website.models import FeedbackStep
    cfg = FeedbackBotSettings.get()
    categories = list(
        FeedbackCategory.objects.filter(is_active=True).order_by('sort_order', 'id')
    )
    username = cfg.bot_username.strip().lstrip('@') if cfg.is_enabled else ''
    with_context = set(
        FeedbackStep.objects.filter(skip_if_source_set=True).values_list('category_id', flat=True)
    )
    items = []
    if username:
        items = [
            {
                'code': c.deep_link_code,
                'title': c.title,
                'emoji': c.emoji,
                'hint': c.widget_hint,
                'context': c.pk in with_context,
            }
            for c in categories if c.deep_link_code
        ]
    form_enabled = bool(cfg.web_form_enabled and categories)
    channels = {
        'telegram_url': f'https://t.me/{username}' if username and (items or form_enabled) else '',
        'email': admin_notify_email(),
        'max_url': cfg.max_url.strip() if cfg.max_url else '',
        'vk_url': cfg.vk_url.strip() if cfg.vk_url else '',
    }
    has_any = form_enabled or items or channels['telegram_url'] or channels['max_url'] or channels['vk_url']
    if not has_any:
        value = {}
    else:
        value = {
            'username': username,
            'items': items,
            'form_enabled': form_enabled,
            'categories': [
                {'id': c.pk, 'title': c.title, 'emoji': c.emoji, 'hint': c.widget_hint}
                for c in categories
            ] if form_enabled else [],
            'max_text_length': cfg.max_text_length,
            'min_text_length': cfg.web_text_min_length,
            'privacy_policy_url': cfg.privacy_policy_url.strip() if cfg.privacy_policy_url else '',
            'channels': channels,
        }
    cache.set(CACHE_KEY, value, CACHE_TTL)
    return value or None


def _page_object(context):
    """(вид источника, pk объекта) для текущей страницы или (None, None).

    Вьюха без Wagtail-страницы может явно задать источник в контексте:
    feedback_source=('rating', <pk>) — так страница рейтинга передаёт выбранный класс."""
    from website.models import ChampionshipPage
    from website.models import Driver
    from website.models import EventPage
    from website.models import StagePage
    from website.models import Track
    explicit = context.get('feedback_source')
    if explicit and explicit[0] in sources.KIND_TO_LETTER and explicit[1]:
        return explicit
    page = context.get('page') or context.get('self')
    for model, kind in ((EventPage, 'stage'), (StagePage, 'hub'), (ChampionshipPage, 'champ')):
        if isinstance(page, model):
            return kind, page.pk
    for key, kind, model in (('driver', 'pilot', Driver), ('track', 'track', Track)):
        obj = context.get(key)
        if isinstance(obj, model):
            return kind, obj.pk
    return None, None


@register.inclusion_tag('includes/feedback_widget.html', takes_context=True)
def feedback_widget(context):
    cfg = _config()
    if not cfg:
        return {'items': [], 'form_enabled': False, 'categories': [], 'channels': {},
                'source_kind': '', 'source_id': '', 'max_text_length': 2000,
                'min_text_length': 1, 'privacy_policy_url': ''}
    kind, pk = _page_object(context)
    letter = sources.KIND_TO_LETTER.get(kind) if kind else None
    items = []
    for it in cfg['items']:
        template = ''
        if letter and it['context']:
            url = sources.build_deep_link(cfg['username'], it['code'], letter, pk)
            if kind == 'rating':
                # класс переключается на странице без перезагрузки — JS виджета подставит актуальный
                template = sources.build_deep_link(cfg['username'], it['code'], letter, '{id}')
        else:
            url = f'https://t.me/{cfg["username"]}?start={it["code"]}'
        items.append({**it, 'url': url, 'template': template})
    channels = dict(cfg['channels'])
    channels['email_url'] = f'mailto:{channels["email"]}' if channels.get('email') else ''
    return {
        'items': items,
        'form_enabled': cfg['form_enabled'],
        'categories': cfg['categories'],
        'channels': channels,
        'source_kind': kind or '',
        'source_id': pk or '',
        'max_text_length': cfg['max_text_length'],
        'min_text_length': cfg.get('min_text_length', 1),
        'privacy_policy_url': cfg.get('privacy_policy_url', ''),
    }
