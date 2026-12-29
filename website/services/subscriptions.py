"""Сервисы подписки: проверка доступа и активация."""

from datetime import timedelta

from django.utils import timezone


def get_subscription(user):
    """Подписка пользователя или None (у анонима и у пользователя без подписки)."""
    if not getattr(user, "is_authenticated", False):
        return None
    try:
        return user.subscription
    except Exception:  # RelatedObjectDoesNotExist и т.п.
        return None


def has_active_subscription(user, now=None):
    """True, если у пользователя есть подписка, оплаченная на момент now."""
    sub = get_subscription(user)
    if sub is None:
        return False
    now = now or timezone.now()
    return sub.paid_until is not None and sub.paid_until > now


def activate_subscription(
    user,
    period_days=None,
    provider="",
    provider_subscription_id="",
    payment_method_id="",
    now=None,
):
    """Выдать/продлить подписку на period_days дней от текущего момента
    (или от конца действующей подписки, если она ещё активна)."""
    from website.models import Subscription, SubscriptionSettings

    now = now or timezone.now()
    if period_days is None:
        period_days = SubscriptionSettings.get().period_days

    sub, created = Subscription.objects.get_or_create(
        user=user,
        defaults={
            "started_at": now,
            "paid_until": now,
            "auto_renew": True,
        },
    )
    base = sub.paid_until if (sub.paid_until and sub.paid_until > now) else now
    sub.paid_until = base + timedelta(days=period_days)
    if created:
        sub.started_at = now
    if provider:
        sub.provider = provider
    if provider_subscription_id:
        sub.provider_subscription_id = provider_subscription_id
    if payment_method_id:
        sub.payment_method_id = payment_method_id
    sub.save()
    return sub
