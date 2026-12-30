"""Страницы подписки: «Подписка» и «Моя подписка», оплата и вебхук."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import HttpResponse
from django.http import JsonResponse
from django.shortcuts import redirect
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods
from django.views.decorators.http import require_POST
from wagtailcache.cache import nocache_page

from website.models import SubscriptionSettings
from website.newsletter import user_from_unsubscribe_token
from website.services.payments import create_subscription_payment
from website.services.payments import get_provider
from website.services.payments import mark_payment_succeeded
from website.services.subscriptions import free_trial_state
from website.services.subscriptions import get_subscription
from website.services.subscriptions import has_active_subscription


@nocache_page
def subscription_page(request):
    """Страница «Подписка»: цена, условия, кнопка оформления.

    Содержимое зависит от пользователя (гостю — вход/регистрация,
    авторизованному — форма оформления), поэтому страницу нельзя отдавать
    из кэша: иначе после входа браузер/прокси покажет гостевую версию.
    """
    settings_obj = SubscriptionSettings.get()
    sub = get_subscription(request.user)
    return render(request, 'website/subscription_page.html', {
        'subscription_settings': settings_obj,
        'subscription': sub,
        'subscription_active': bool(sub and sub.is_active),
    })


@login_required
@require_POST
@nocache_page
def subscription_checkout(request):
    """Оформление подписки: создаёт заявку на оплату.

    Пока платёжный провайдер не выбран, работает ручной режим (manual):
    заявка попадает в админку как «Ожидает оплаты», администратор отмечает
    оплату — подписка активируется.
    """
    settings_obj = SubscriptionSettings.get()
    if not settings_obj.enabled:
        messages.error(request, 'Подписка пока недоступна.')
        return redirect('subscription')
    if has_active_subscription(request.user):
        messages.info(request, 'У вас уже есть активная подписка.')
        return redirect('subscription_account')
    create_subscription_payment(request.user)
    messages.success(
        request,
        'Заявка на подписку создана. Оплата будет подтверждена — после этого '
        'платные статьи откроются автоматически.',
    )
    return redirect('subscription_account')


@login_required
@nocache_page
def subscription_account(request):
    """«Моя подписка»: статус, срок окончания, автопродление и платежи."""
    sub = get_subscription(request.user)

    if request.method == 'POST':
        action = request.POST.get('action')
        if sub is not None and action in ('enable_auto_renew', 'disable_auto_renew'):
            sub.auto_renew = action == 'enable_auto_renew'
            sub.save(update_fields=['auto_renew', 'updated_at'])
            if sub.auto_renew:
                messages.success(request, 'Автопродление включено.')
            else:
                until = sub.paid_until.strftime('%d.%m.%Y') if sub.paid_until else ''
                messages.success(
                    request,
                    'Подписка отменена: автопродление выключено. '
                    f'Доступ сохранится до {until}.',
                )
        elif action == 'set_newsletter':
            profile = getattr(request.user, 'profile', None)
            if profile is not None:
                enabled = request.POST.get('newsletter') == '1'
                profile.newsletter_opt_in = enabled
                profile.save(update_fields=['newsletter_opt_in', 'updated_at'])
                messages.success(
                    request,
                    'Рассылка включена.' if enabled else 'Рассылка отключена.',
                )
            return redirect(reverse('subscription_account') + '#newsletter')
        elif action == 'emulate_pay':
            # Эмулятор оплаты для тестов (до подключения реального
            # провайдера): «Оплатить» отмечает ожидающий платёж оплаченным.
            payment = (
                request.user.subscription_payments
                .filter(status='pending')
                .order_by('-created_at')
                .first()
            )
            if payment is None:
                messages.info(request, 'Нет ожидающих платежей.')
            else:
                mark_payment_succeeded(payment)
                messages.success(
                    request,
                    'Оплата прошла (тестовый режим). Подписка активирована.',
                )
        return redirect('subscription_account')

    payments = list(request.user.subscription_payments.select_related('subscription')[:20])
    pending_payment = next((p for p in payments if p.status == 'pending'), None)
    profile = getattr(request.user, 'profile', None)
    return render(request, 'website/subscription_account.html', {
        'subscription': sub,
        'subscription_active': bool(sub and sub.is_active),
        'subscription_settings': SubscriptionSettings.get(),
        'payments': payments,
        'pending_payment': pending_payment,
        'newsletter_opt_in': bool(getattr(profile, 'newsletter_opt_in', False)),
    })


@login_required
@require_POST
@nocache_page
def subscription_trial_toggle(request):
    """Включение/выключение пробного доступа 24 ч / 3 материала из ЛК.

    Тумблер в блоке «Подписка» (кабинеты пилота, команды, организатора):
    включение стартует окно с текущего момента; выключить можно, только пока
    не прочитана ни одна платная статья. После первого чтения доступ уже
    расходуется и не сбрасывается.
    """
    next_url = request.POST.get('next') or ''
    if not (next_url and url_has_allowed_host_and_scheme(
        next_url,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    )):
        next_url = reverse('subscription_account')

    profile = getattr(request.user, 'profile', None)
    cfg = SubscriptionSettings.get()
    if profile is None or not cfg.free_trial_enabled:
        messages.error(request, 'Пробный доступ сейчас недоступен.')
        return redirect(next_url)
    if has_active_subscription(request.user):
        messages.info(request, 'У вас уже есть активная подписка.')
        return redirect(next_url)

    action = request.POST.get('action')
    state = free_trial_state(request.user)
    if action == 'activate':
        if state['started'] or state['exhausted']:
            messages.info(request, 'Пробный доступ уже активирован или использован.')
        else:
            profile.free_trial_started_at = timezone.now()
            profile.save(update_fields=['free_trial_started_at', 'updated_at'])
            messages.success(
                request,
                f'Пробный доступ активирован: {cfg.free_trial_hours} ч / '
                f'{cfg.free_trial_articles} материала.',
            )
    elif action == 'disable':
        if (state['started'] and state['articles_read'] == 0
                and profile.free_trial_started_at):
            profile.free_trial_started_at = None
            profile.save(update_fields=['free_trial_started_at', 'updated_at'])
            messages.success(request, 'Пробный доступ выключен — его можно включить позже.')
        else:
            messages.error(request, 'Пробный доступ уже используется — отключить его нельзя.')
    return redirect(next_url)


@nocache_page
@require_http_methods(['GET', 'POST'])
def newsletter_unsubscribe(request, token):
    """Отписка от новостной рассылки по ссылке из письма (без входа).

    GET показывает подтверждение (почтовые сканеры ссылок не должны
    отписывать человека), POST выключает рассылку.
    """
    user = user_from_unsubscribe_token(token)
    if user is None:
        return render(request, 'website/newsletter_unsubscribe.html', {
            'invalid_token': True,
        }, status=400)

    profile = getattr(user, 'profile', None)
    if request.method == 'POST':
        if profile is None:
            from accounts.models import UserProfile
            profile, _ = UserProfile.objects.get_or_create(user=user)
        profile.newsletter_opt_in = False
        profile.save(update_fields=['newsletter_opt_in', 'updated_at'])
        return render(request, 'website/newsletter_unsubscribe.html', {
            'done': True,
            'user_email': user.email,
        })

    return render(request, 'website/newsletter_unsubscribe.html', {
        'user_email': user.email,
        'already_unsubscribed': not bool(getattr(profile, 'newsletter_opt_in', False)),
    })


@csrf_exempt
@require_POST
def subscription_webhook(request, provider_code):
    """Вебхук платёжного провайдера (подключается, когда выбран провайдер).

    Сейчас активен только ручной режим, у которого вебхука нет — неизвестный
    провайдер получает 404.
    """
    provider = get_provider()
    if provider.code != provider_code:
        return HttpResponse(status=404)
    result = provider.handle_webhook(request)
    if result is None:
        return HttpResponse(status=404)
    if result is False:
        return HttpResponse(status=400)
    return JsonResponse({'ok': True})
