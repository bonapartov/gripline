"""Админ-эндпоинты подписки (регистрируются в wagtail_hooks.py)."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import HttpResponseForbidden
from django.shortcuts import get_object_or_404
from django.shortcuts import redirect
from django.shortcuts import render
from django.urls import reverse

from website.models import Payment
from website.services.payments import mark_payment_succeeded


def _can_change(user):
    return user.is_staff and user.has_perm('website.change_payment')


@login_required
def payment_mark_succeeded(request, pk):
    """Отметить ожидающий платёж оплаченным и активировать подписку
    (ручной режим, пока платёжный провайдер не подключён).

    GET — страница подтверждения (с формой и CSRF), POST — действие.
    """
    if not _can_change(request.user):
        return HttpResponseForbidden()
    payment = get_object_or_404(Payment.objects.select_related('user'), pk=pk)

    if request.method == 'POST':
        if payment.status != 'pending':
            messages.info(request, 'Платёж уже обработан.')
        else:
            mark_payment_succeeded(payment)
            messages.success(
                request,
                f'Платёж {payment.user.email} отмечен оплаченным — подписка активирована.',
            )
        return redirect(reverse('website_payment_modeladmin_index'))

    return render(request, 'subscription/admin/mark_paid_confirm.html', {
        'payment': payment,
    })
