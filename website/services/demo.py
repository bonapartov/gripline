"""Демо-пилоты (demo/management/commands/setup_demo_accounts.py) — карточки Driver со slug
`demo-pilot-N`. Они нужны только внутри демо-режима (демо-команда приглашает демо-пилотов), в
публичный поиск, сравнение и списки попадать не должны."""

import logging

DEMO_DRIVER_SLUG_PREFIX = 'demo-pilot-'
logger = logging.getLogger(__name__)

# Вход, выход и восстановление пароля — не изменение демо-данных: демо-сессия
# не должна мешать войти в реальный аккаунт или выйти из демо.
AUTH_PATH_PREFIXES = (
    '/accounts/login/',
    '/accounts/logout/',
    '/accounts/password-reset/',
    '/teams/login/',
    '/teams/logout/',
    '/organizers/login/',
    '/auth/',
)


def is_auth_path(path):
    """True для страниц входа/выхода/восстановления пароля."""
    return bool(path) and path.startswith(AUTH_PATH_PREFIXES)


def is_demo_user(user):
    """True для аккаунта из DemoSlot (демо-режим только для просмотра)."""
    if not getattr(user, 'is_authenticated', False):
        return False
    cached = getattr(user, '_is_demo_user_cache', None)
    if cached is not None:
        return cached
    try:
        from demo.models import DemoSlot
        result = DemoSlot.objects.filter(user_id=user.pk).exists()
    except Exception:  # noqa: BLE001 — таблицы demo может не быть при migrate
        result = False
    try:
        user._is_demo_user_cache = result
    except Exception:  # noqa: BLE001
        pass
    return result


def release_demo_slot(user):
    """Освободить DemoSlot при выходе демо-пользователя."""
    if not getattr(user, 'pk', None):
        return
    try:
        from demo.models import DemoSlot
        DemoSlot.objects.filter(user_id=user.pk, is_occupied=True).update(
            is_occupied=False, occupied_until=None,
        )
    except Exception:  # noqa: BLE001
        logger.exception('demo: не удалось освободить слот пользователя %s', user.pk)


def without_demo(queryset):
    """Убирает демо-пилотов из queryset Driver для публичных списков и поиска."""
    return queryset.exclude(slug__startswith=DEMO_DRIVER_SLUG_PREFIX)


def search_drivers(query, limit=10):
    """Поиск опубликованных (не демо) пилотов по фамилии/имени: каждое слово запроса должно
    встретиться в фамилии или имени. full_name у Driver — свойство, по нему фильтровать нельзя."""
    from django.db.models import Q

    from website.models import Driver
    words = (query or '').split()[:3]
    if not words or len(' '.join(words)) < 2:
        return Driver.objects.none()
    qs = without_demo(Driver.objects.filter(live=True))
    for word in words:
        qs = qs.filter(Q(last_name__icontains=word) | Q(first_name__icontains=word))
    return qs.order_by('last_name', 'first_name')[:limit]
