"""Уведомления подписчикам: письма о напоминании, оплате, ошибке списания.

Каждая отправка пишется в журнал SubscriptionNotification (кто, тип, канал,
статус, ошибка) — он показывается в админке («информер» отправленных
напоминаний). Письма строятся на общем шаблоне templates/emails/base.html.
"""

import logging

from django.conf import settings

from website.mail import send_templated_mail
from website.newsletter import unsubscribe_url
from website.services.pricing import get_subscription_price

logger = logging.getLogger(__name__)


def _base_url():
    return getattr(settings, "BASE_URL", "") or ""


def notify_email(user, subscription, kind, template, subject, context=None):
    """Отправить письмо и записать результат в журнал уведомлений.

    Всегда возвращает запись SubscriptionNotification (или None, если
    записать не удалось). Исключения почты наружу не пробрасываются —
    сбой отправки не должен ломать оплату/продление.
    """
    from website.models import SubscriptionNotification

    context = dict(context or {})
    email = (getattr(user, "email", "") or "").strip()
    record = None
    if not email:
        record = SubscriptionNotification.objects.create(
            user=user,
            subscription=subscription,
            kind=kind,
            channel="email",
            status="error",
            error="У пользователя не указан email",
        )
        return record

    try:
        send_templated_mail(template, subject, [email], context)
        record = SubscriptionNotification.objects.create(
            user=user,
            subscription=subscription,
            kind=kind,
            channel="email",
            status="sent",
        )
    except Exception as exc:  # noqa: BLE001 — журналируем любую ошибку SMTP
        logger.exception("subscription notification %s не отправлено", kind)
        record = SubscriptionNotification.objects.create(
            user=user,
            subscription=subscription,
            kind=kind,
            channel="email",
            status="error",
            error=str(exc)[:2000],
        )
    return record


def subscription_email_context(subscription, extra=None):
    """Общий контекст писем о подписке: дата окончания, ссылка в ЛК."""
    from website.models import SubscriptionSettings

    settings_obj = SubscriptionSettings.get()
    price_info = get_subscription_price(settings_obj)
    context = {
        "paid_until": subscription.paid_until.strftime("%d.%m.%Y"),
        "days_left": subscription.days_left,
        "price": price_info.final_price,
        "account_url": f"{_base_url()}/subscription/account/",
        "subscription_url": f"{_base_url()}{settings_obj.subscription_page_url}",
        "unsubscribe_url": unsubscribe_url(subscription.user),
    }
    if extra:
        context.update(extra)
    return context


def send_renewal_reminder(subscription):
    """Напоминание перед окончанием подписки (если включено автопродление —
    предупреждаем о списании; если нет — приглашаем продлить вручную)."""
    context = subscription_email_context(
        subscription,
        {
            "auto_renew": subscription.auto_renew,
            "rows": [
                ("Подписка", "Gripline — платные статьи"),
                ("Оплачено до", subscription.paid_until.strftime("%d.%m.%Y")),
                ("Автопродление", "включено" if subscription.auto_renew else "выключено"),
            ],
        },
    )
    return notify_email(
        subscription.user,
        subscription,
        "reminder",
        "subscription_reminder",
        "Напоминание о продлении подписки Gripline",
        context,
    )


def send_payment_success(subscription, amount=None):
    from website.models import SubscriptionSettings

    settings_obj = SubscriptionSettings.get()
    amount = get_subscription_price(settings_obj).final_price if amount is None else amount
    context = subscription_email_context(
        subscription,
        {
            "amount": amount,
            "rows": [
                ("Подписка", "Gripline — платные статьи"),
                ("Сумма", f"{amount} ₽"),
                ("Оплачено до", subscription.paid_until.strftime("%d.%m.%Y")),
            ],
        },
    )
    return notify_email(
        subscription.user,
        subscription,
        "payment_success",
        "subscription_payment_success",
        "Оплата подписки Gripline получена",
        context,
    )


def send_payment_failed(user, subscription, error=""):
    context = subscription_email_context(
        subscription,
        {
            "auto_renew": subscription.auto_renew,
            "error": error,
            "rows": [
                ("Подписка", "Gripline — платные статьи"),
                ("Оплачено до", subscription.paid_until.strftime("%d.%m.%Y")),
            ],
        },
    )
    return notify_email(
        user,
        subscription,
        "payment_failed",
        "subscription_payment_failed",
        "Не удалось продлить подписку Gripline",
        context,
    )
