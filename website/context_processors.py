"""Контекст-процессоры сайта."""

def seo_site(request):
    """Настройки SEO и признак noindex для служебных разделов.

    Таблица SeoAdvancedSettings может ещё не существовать в момент первичной
    миграции/рендера ошибки — тогда просто не добавляем переменные и сайт
    продолжает работать.
    """
    from .models import SeoAdvancedSettings

    try:
        settings_obj = SeoAdvancedSettings.get()
    except Exception:  # noqa: BLE001 — таблицы может ещё не быть при migrate
        settings_obj = None

    context = {}
    if settings_obj is not None:
        context["seo_site"] = settings_obj

    path = getattr(request, "path", "") or ""
    # Служебные и UGC-разделы не должны попадать в индекс. Не закрываем их
    # в robots.txt: noindex должен быть виден роботу, иначе URL может
    # остаться в индексе.
    if path.startswith("/accounts/") or path.startswith("/search/"):
        context["seo_noindex"] = True
    return context


def subscriptions(request):
    """Настройки подписки, тексты блока предложения, акция и признак активной
    подписки для всех шаблонов (иконка платной статьи, CTA у обрыва, ссылки на
    страницу «Подписка»)."""
    from .models import PaywallOfferSettings
    from .models import SubscriptionPromoSettings
    from .models import SubscriptionSettings
    from .services.demo import is_auth_path
    from .services.demo import is_demo_user
    from .services.pricing import get_subscription_price
    from .services.subscriptions import free_trial_state
    from .services.subscriptions import get_subscription
    from .services.subscriptions import has_active_subscription

    context = {}
    try:
        context["subscription_settings"] = SubscriptionSettings.get()
    except Exception:  # noqa: BLE001 — таблицы может ещё не быть при migrate
        context["subscription_settings"] = None
    try:
        context["offer_settings"] = PaywallOfferSettings.get()
    except Exception:  # noqa: BLE001
        context["offer_settings"] = None
    try:
        context["promo_settings"] = SubscriptionPromoSettings.get()
    except Exception:  # noqa: BLE001
        context["promo_settings"] = None
    try:
        context["subscription_price"] = get_subscription_price(
            context.get("subscription_settings"), context.get("promo_settings")
        )
    except Exception:  # noqa: BLE001
        context["subscription_price"] = None
    user = getattr(request, "user", None)
    try:
        context["demo_mode"] = (
            is_demo_user(user)
            and not is_auth_path(getattr(request, "path", "") or "")
        )
    except Exception:  # noqa: BLE001
        context["demo_mode"] = bool(getattr(request, "is_demo_mode", False))
    try:
        context["user_has_subscription"] = has_active_subscription(user)
    except Exception:  # noqa: BLE001
        context["user_has_subscription"] = False
    try:
        subscription = get_subscription(user)
    except Exception:  # noqa: BLE001
        subscription = None
    context["user_subscription"] = subscription
    context["user_subscription_active"] = bool(subscription and subscription.is_active)
    try:
        context["user_free_trial"] = (
            free_trial_state(user)
            if getattr(user, "is_authenticated", False)
            else None
        )
    except Exception:  # noqa: BLE001
        context["user_free_trial"] = None
    return context
