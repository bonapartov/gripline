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


def free_trial_state(user, now=None):
    """Состояние бесплатного пробного доступа пользователя.

    Возвращает dict: enabled, authenticated, started, active, exhausted,
    articles_read, remaining, expires_at. Пробный доступ — один раз:
    отсчёт идёт от первого прочтения платной статьи; после окончания окна
    (free_trial_hours) или исчерпания лимита (free_trial_articles) доступ
    закрывается навсегда.
    """
    from website.models import FreeArticleRead, SubscriptionSettings
    from website.services.demo import is_demo_user

    cfg = SubscriptionSettings.get()
    now = now or timezone.now()
    state = {
        "enabled": bool(cfg.free_trial_enabled),
        "authenticated": bool(getattr(user, "is_authenticated", False)),
        "started": False,
        "active": False,
        "exhausted": False,
        "articles_read": 0,
        "remaining": cfg.free_trial_articles if cfg.free_trial_enabled else 0,
        "expires_at": None,
    }
    if is_demo_user(user):
        state["exhausted"] = True
        return state
    if not cfg.free_trial_enabled:
        return state
    if not state["authenticated"]:
        # для анонима пробный доступ доступен после регистрации
        state["active"] = True
        return state

    profile = getattr(user, "profile", None)
    activated_at = getattr(profile, "free_trial_started_at", None)
    reads = list(
        FreeArticleRead.objects.filter(user=user).order_by("created_at").values_list(
            "article_id", "created_at"
        )
    )
    starts = [ts for ts in (activated_at, reads[0][1] if reads else None) if ts]
    if not starts:
        state["active"] = True
        return state

    started_at = min(starts)
    expires_at = started_at + timedelta(hours=cfg.free_trial_hours)
    articles_read = len({row[0] for row in reads})
    state.update(
        started=True,
        articles_read=articles_read,
        expires_at=expires_at,
        remaining=max(cfg.free_trial_articles - articles_read, 0),
    )
    state["active"] = now < expires_at and articles_read < cfg.free_trial_articles
    state["exhausted"] = not state["active"]
    return state


def try_free_read(user, article, now=None):
    """Проверить и зафиксировать бесплатное прочтение платной статьи.

    Возвращает True, если доступ разрешён (и прочтение записано, если статья
    ещё не читалась в рамках пробного доступа). Анонимам и при выключенном
    пробном доступе — False.
    """
    from website.models import FreeArticleRead, SubscriptionSettings
    from website.services.demo import is_demo_user

    if not getattr(user, "is_authenticated", False):
        return False
    if is_demo_user(user):
        return False
    cfg = SubscriptionSettings.get()
    if not cfg.free_trial_enabled:
        return False
    now = now or timezone.now()

    profile = getattr(user, "profile", None)
    activated_at = getattr(profile, "free_trial_started_at", None)
    reads = list(
        FreeArticleRead.objects.filter(user=user).order_by("created_at").values_list(
            "article_id", "created_at"
        )
    )
    starts = [ts for ts in (activated_at, reads[0][1] if reads else None) if ts]
    expires_at = (
        min(starts) + timedelta(hours=cfg.free_trial_hours) if starts else None
    )
    if expires_at is not None and now >= expires_at:
        return False

    if not reads:
        FreeArticleRead.objects.create(user=user, article=article)
        return True

    article_ids = {row[0] for row in reads}
    if article.pk in article_ids:
        return True
    if len(article_ids) >= cfg.free_trial_articles:
        return False
    FreeArticleRead.objects.get_or_create(user=user, article=article)
    return True
