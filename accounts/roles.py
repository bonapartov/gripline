"""Единый расчёт ролей пользователя и маршрутизация после входа.

Один email — один аккаунт. Роли аккаунта:
- pilot   — подтверждённая заявка DriverClaim с привязанным пилотом;
- manager — активная запись TeamManager;
- reader  — явная роль читателя в UserProfile.roles (сохраняется при
            добавлении других ролей);

Организатор стоит обособленно: OrganizerProfile не входит в общий выбор
кабинетов и всегда ведёт в кабинет организатора.
"""

from django.urls import reverse

ROLE_PILOT = 'pilot'
ROLE_MANAGER = 'manager'
ROLE_READER = 'reader'

ROLE_KEYS = (ROLE_PILOT, ROLE_MANAGER, ROLE_READER)


def organizer_profile(user):
    if not getattr(user, 'is_authenticated', False):
        return None
    try:
        return user.organizer_profile
    except Exception:  # noqa: BLE001 — OneToOne может отсутствовать
        return None


def get_non_organizer_roles(user):
    """Активные роли аккаунта (без организатора), в стабильном порядке."""
    if not getattr(user, 'is_authenticated', False):
        return []

    from .models import DriverClaim
    from teams.models import TeamManager

    roles = []

    profile = getattr(user, 'profile', None)
    if profile is not None and ROLE_READER in (profile.roles or []):
        roles.append({
            'key': ROLE_READER,
            'label': 'Читатель',
            'title': 'Моя подписка',
            'description': 'Подписка, пробный доступ и история платежей',
            'icon': 'fa-star',
            'url': reverse('subscription_account'),
        })

    claim = (
        DriverClaim.objects
        .filter(user=user, status='approved', driver__isnull=False)
        .select_related('driver')
        .order_by('-reviewed_at', '-created_at')
        .first()
    )
    if claim is not None:
        roles.append({
            'key': ROLE_PILOT,
            'label': 'Пилот',
            'title': claim.driver.full_name,
            'description': 'Личный кабинет пилота: профиль, заявки, документы',
            'icon': 'fa-helmet-safety',
            'url': reverse('accounts:profile'),
        })

    manager = (
        TeamManager.objects
        .filter(user=user, is_active=True)
        .select_related('team')
        .order_by('id')
        .first()
    )
    if manager is not None:
        roles.append({
            'key': ROLE_MANAGER,
            'label': 'Руководитель команды',
            'title': manager.team.name,
            'description': 'Кабинет команды: состав, заявки, финансы',
            'icon': 'fa-users',
            'url': reverse('teams:dashboard'),
        })

    return roles


def role_keys(user):
    return [role['key'] for role in get_non_organizer_roles(user)]


def role_by_key(user, key):
    for role in get_non_organizer_roles(user):
        if role['key'] == key:
            return role
    return None


def default_role_home(user):
    """Куда вернуть пользователя, если явная цель перехода не задана."""
    org = organizer_profile(user)
    if org is not None:
        if org.status == 'active':
            return reverse('organizers:dashboard')
        return reverse('organizers:pending')
    keys = role_keys(user)
    if ROLE_READER in keys:
        return reverse('subscription_account')
    if ROLE_MANAGER in keys:
        return reverse('teams:dashboard')
    if ROLE_PILOT in keys:
        return reverse('accounts:profile')
    return reverse('accounts:profile')


def post_login_url(user, next_url=''):
    """Маршрут после успешной аутентификации (next — если безопасный)."""
    if next_url:
        return next_url
    org = organizer_profile(user)
    if org is not None:
        if org.status == 'active':
            return reverse('organizers:dashboard')
        return reverse('organizers:pending')
    roles = get_non_organizer_roles(user)
    if len(roles) == 1:
        return roles[0]['url']
    if len(roles) > 1:
        return reverse('accounts:role_switch')
    # Нет активных ролей: профиль сам покажет ожидание заявки/онбординг.
    return reverse('accounts:profile')


def candidate_label(user):
    """Подпись аккаунта в выборе для старых дублей email (до разделения)."""
    roles = get_non_organizer_roles(user)
    if roles:
        parts = [f"{r['label']}: {r['title']}" for r in roles]
        return ' · '.join(parts)
    org = organizer_profile(user)
    if org is not None:
        return 'Организатор'
    full_name = (user.get_full_name() or '').strip()
    return full_name or user.email
