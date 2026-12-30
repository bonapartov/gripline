"""Платёжный слой подписки: абстракция над провайдером.

Конкретный провайдер (ЮKassa / CloudPayments / Т-Банк) выбирается отдельно;
до него работает «ручной» режим (manual): заявка на подписку создаётся как
Payment со статусом «Ожидает оплаты», администратор в админке отмечает
оплату — подписка активируется. Когда провайдер подключён, добавляется его
класс (create_payment / handle_webhook), остальной код не меняется.
"""

import logging

from django.db import transaction
from django.utils import timezone

logger = logging.getLogger(__name__)


class PaymentProvider:
    """Интерфейс платёжного провайдера."""

    code = "manual"
    # Умеет ли провайдер списывать деньги с сохранённой карты без участия
    # пользователя (рекуррентные платежи для автопродления).
    supports_recurring = False

    def create_payment(self, user, amount, description=""):
        raise NotImplementedError

    def charge_subscription(self, subscription):
        """Списать очередной год подписки с сохранённого способа оплаты.
        Возвращает Payment (pending/succeeded) или None, если списание
        невозможно/не требуется."""
        raise NotImplementedError

    def cancel_subscription(self, subscription):
        """Отключить автопродление на стороне провайдера."""
        raise NotImplementedError

    def handle_webhook(self, request):
        raise NotImplementedError


class ManualProvider(PaymentProvider):
    """Ручной режим: создаёт платёж «Ожидает оплаты», оплату подтверждает
    администратор кнопкой в админке (PaymentAdmin → «Отметить оплаченным»).
    Рекуррентных списаний нет — автопродление обрабатывается позже, когда
    будет выбран платёжный провайдер."""

    code = "manual"
    supports_recurring = False

    def create_payment(self, user, amount, description=""):
        from website.models import Payment

        return Payment.objects.create(
            user=user,
            provider=self.code,
            amount=amount,
            status="pending",
            description=description,
        )

    def handle_webhook(self, request):
        return None


def get_provider():
    """Текущий провайдер. Пока провайдер не выбран — ручной режим."""
    return ManualProvider()


def create_subscription_payment(user):
    """Создать заявку на оплату годовой подписки (с учётом акции)."""
    from website.models import Payment, SubscriptionSettings
    from website.services.pricing import get_subscription_price

    settings_obj = SubscriptionSettings.get()
    price_info = get_subscription_price(settings_obj)
    description = f"Подписка Gripline на {settings_obj.period_label}"
    if price_info.has_discount:
        description += f" — {price_info.discount_label}"
    # Не плодим дубли: если у пользователя уже есть ожидающий платёж — берём его.
    existing = Payment.objects.filter(
        user=user, status="pending", provider="manual"
    ).order_by("-created_at").first()
    if existing is not None:
        return existing
    return get_provider().create_payment(user, price_info.final_price, description)


def mark_payment_succeeded(payment, provider_payment_id="", paid_at=None):
    """Отметить платёж оплаченным: активировать/продлить подписку и
    отправить подтверждение. Идемпотентно: повторный вызов ничего не делает."""
    from website.models import SubscriptionSettings
    from website.services.subscription_notifications import send_payment_success
    from website.services.subscriptions import activate_subscription

    if payment.status == "succeeded":
        return payment

    now = paid_at or timezone.now()
    settings_obj = SubscriptionSettings.get()
    with transaction.atomic():
        payment = type(payment).objects.select_for_update().get(pk=payment.pk)
        if payment.status == "succeeded":
            return payment
        payment.status = "succeeded"
        payment.paid_at = now
        if provider_payment_id:
            payment.provider_payment_id = provider_payment_id
        payment.save(update_fields=["status", "paid_at", "provider_payment_id", "updated_at"])
        subscription = activate_subscription(
            payment.user,
            period_days=settings_obj.period_days,
            provider=payment.provider,
        )
        payment.subscription = subscription
        payment.save(update_fields=["subscription"])

    send_payment_success(subscription, amount=payment.amount)
    return payment


def mark_payment_failed(payment, error=""):
    """Платёж не прошёл (например, ошибка списания при автопродлении)."""
    from website.models import Subscription
    from website.services.subscription_notifications import send_payment_failed

    if payment.status == "pending":
        payment.status = "canceled"
        payment.save(update_fields=["status", "updated_at"])
    try:
        subscription = payment.subscription or Subscription.objects.get(user=payment.user)
    except Subscription.DoesNotExist:
        subscription = None
    if subscription is not None:
        send_payment_failed(payment.user, subscription, error=error)
    return payment


def mark_payment_failed_for_subscription(subscription, error=""):
    """Создать запись о неудачной попытке автопродления и уведомить."""
    from website.models import Payment, SubscriptionSettings
    from website.services.pricing import get_subscription_price

    settings_obj = SubscriptionSettings.get()
    payment = Payment.objects.create(
        user=subscription.user,
        subscription=subscription,
        provider=subscription.provider or get_provider().code,
        amount=get_subscription_price(settings_obj).final_price,
        status="canceled",
        description="Автопродление подписки (ошибка списания)",
    )
    from website.services.subscription_notifications import send_payment_failed

    send_payment_failed(subscription.user, subscription, error=error)
    return payment


def process_due_renewals(now=None, dry_run=False):
    """Автопродление подписок: списание с привязанной карты для подписок
    с auto_renew, у которых истёк paid_until.

    Пока активен ручной режим (провайдер не выбран) рекуррентных списаний
    нет — возвращаем пустой список. После подключения провайдера его
    charge_subscription() вызывается здесь (ошибки — через
    mark_payment_failed_for_subscription).
    """
    from website.models import Subscription

    provider = get_provider()
    if not getattr(provider, "supports_recurring", False):
        return []

    now = now or timezone.now()
    due = Subscription.objects.filter(
        auto_renew=True, paid_until__lte=now
    ).select_related("user")
    processed = []
    for sub in due:
        if dry_run:
            processed.append(sub.pk)
            continue
        try:
            payment = provider.charge_subscription(sub)
        except Exception as exc:  # noqa: BLE001
            logger.exception("renewal charge failed for subscription %s", sub.pk)
            payment = mark_payment_failed_for_subscription(sub, str(exc))
        if payment is not None:
            processed.append(payment.pk)
    return processed
