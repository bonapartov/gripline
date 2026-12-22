"""Публичная точка входа в бота обратной связи: /feedback/.

Статичная ссылка для мест, где нельзя подставить юзернейм из настроек (HTML
футера, лежащий в БД сниппета, письма, соцсети): адрес бота живёт в админке и
при смене не требует правки каждого места. ?c=<код категории> открывает сразу её.
"""
import re

from django.http import HttpResponseRedirect
from django.http import JsonResponse
from django.middleware.csrf import get_token
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_GET
from django.views.decorators.http import require_POST
from wagtailcache.cache import nocache_page

from website.services.balance_limits import client_ip

from . import web_form


CODE_RE = re.compile(r'^[A-Za-z0-9]{1,10}$')


@nocache_page  # редирект зависит от настроек бота: не кэшировать
@require_GET
def feedback_redirect(request):
    from website.models import FeedbackBotSettings
    cfg = FeedbackBotSettings.get()
    username = cfg.bot_username.strip().lstrip('@')
    if not cfg.is_enabled or not username:
        return HttpResponseRedirect('/')
    url = f'https://t.me/{username}'
    code = request.GET.get('c', '')
    if CODE_RE.match(code):
        url += f'?start={code}'
    return HttpResponseRedirect(url)


@require_GET
@ensure_csrf_cookie
@never_cache
def feedback_csrf(request):
    """CSRF-токен для формы в виджете: страницы сайта кэшируются wagtailcache,
    поэтому токен нельзя зашивать в кэшированный HTML."""
    return JsonResponse({'token': get_token(request)})


@require_POST
def web_feedback_submit(request):
    if (request.POST.get('website') or '').strip():
        return JsonResponse({'ok': True, 'number': None, 'message': 'Спасибо! Обращение принято.'})

    ip = client_ip(request)
    if not web_form.rate_limit_allows(ip):
        return JsonResponse(
            {'ok': False, 'message': 'Слишком много обращений. Попробуйте позже.'},
            status=429,
        )

    form = web_form.WebFeedbackForm(request.POST)
    if not form.is_valid():
        errors = {
            field: [msg for error in errs for msg in error.messages]
            for field, errs in form.errors.as_data().items()
            if field != 'website'
        }
        first = next((msgs[0] for msgs in errors.values() if msgs), 'Проверьте заполнение формы.')
        return JsonResponse({'ok': False, 'message': first, 'errors': errors}, status=400)

    feedback = web_form.create_web_feedback(form)
    web_form.consume_rate_limit(ip)
    web_form.notify_admins(feedback)
    auto_reply = web_form.send_auto_reply(feedback)

    message = f'Спасибо! Обращение №{feedback.pk} принято.'
    if auto_reply:
        message += ' Автоответ отправлен на e-mail.'
    elif form.contact_kind:
        message += ' Ответ придёт на указанный контакт.'
    return JsonResponse({'ok': True, 'number': feedback.pk, 'message': message, 'auto_reply': auto_reply})
