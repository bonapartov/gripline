"""Страницы подписки: «Подписка» и «Моя подписка», оплата и вебхук."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import HttpResponse
from django.http import JsonResponse
from django.shortcuts import redirect
from django.shortcuts import render
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST
from wagtailcache.cache import nocache_page

from website.models import SubscriptionSettings
from website.services.payments import create_subscription_payment
from website.services.payments import get_provider
from website.services.payments import mark_payment_succeeded
from website.services.subscriptions import get_subscription
from website.services.subscriptions import has_active_subscription


def subscription_page(request):
    """Публичная страница «Подписка»: цена, условия, кнопка оформления."""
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
                messages.success(
                    request,
                    'Автопродление выключено. Доступ сохранится до конца оплаченного периода.',
                )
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
    return render(request, 'website/subscription_account.html', {
        'subscription': sub,
        'subscription_active': bool(sub and sub.is_active),
        'subscription_settings': SubscriptionSettings.get(),
        'payments': payments,
        'pending_payment': pending_payment,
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
