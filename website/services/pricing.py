"""Расчёт акционной цены подписки.

Базовая цена — SubscriptionSettings.price. Если в акции задан процент,
новая цена = price * (100 - percent) / 100; если задана сумма —
price - amount (не ниже нуля). При обоих полях приоритет у процента.
Старая цена при активной скидке — базовая цена; если скидка не задана,
показывается необязательная «старая цена» из акции (old_price).
"""

from dataclasses import dataclass
from decimal import Decimal
from decimal import ROUND_HALF_UP


@dataclass(frozen=True)
class SubscriptionPrice:
    base_price: Decimal
    final_price: Decimal
    old_price: Decimal | None
    has_discount: bool
    discount_label: str


def _rub(value):
    return Decimal(value).quantize(Decimal("1"), rounding=ROUND_HALF_UP)


def _num(value):
    text = format(Decimal(value), "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def get_subscription_price(settings_obj=None, promo_obj=None):
    from website.models import SubscriptionPromoSettings
    from website.models import SubscriptionSettings

    if settings_obj is None:
        settings_obj = SubscriptionSettings.get()
    if promo_obj is None:
        promo_obj = SubscriptionPromoSettings.get()

    base = Decimal(settings_obj.price)
    percent = promo_obj.discount_percent
    amount = promo_obj.discount_amount

    if percent and percent > 0:
        final = _rub(base * (Decimal("100") - Decimal(percent)) / Decimal("100"))
        return SubscriptionPrice(
            base_price=base,
            final_price=max(final, Decimal("0")),
            old_price=base,
            has_discount=True,
            discount_label=f"Скидка {percent}%",
        )
    if amount and amount > 0:
        final = max(_rub(base - Decimal(amount)), Decimal("0"))
        old = base
        effective = base - final
        if base > 0 and effective > 0:
            calc_percent = (effective / base * Decimal("100")).quantize(
                Decimal("0.1"), rounding=ROUND_HALF_UP
            )
            percent_text = _num(calc_percent).replace(".", ",")
            label = f"Скидка {percent_text}%"
        else:
            label = "Скидка 0%" if base > 0 else ""
        return SubscriptionPrice(
            base_price=base,
            final_price=final,
            old_price=old,
            has_discount=bool(label),
            discount_label=label,
        )
    return SubscriptionPrice(
        base_price=base,
        final_price=base,
        old_price=promo_obj.old_price if promo_obj.old_price else None,
        has_discount=False,
        discount_label="",
    )
