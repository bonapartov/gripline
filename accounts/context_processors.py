"""Контекст ролей для шапки и переключателя кабинетов."""

from .roles import ROLE_MANAGER
from .roles import ROLE_PILOT
from .roles import ROLE_READER
from .roles import get_non_organizer_roles


def roles(request):
    user = getattr(request, 'user', None)
    if not getattr(user, 'is_authenticated', False):
        return {
            'user_roles': [],
            'user_roles_count': 0,
            'active_role_key': '',
            'has_pilot_role': False,
            'has_manager_role': False,
            'has_reader_role': False,
            'pending_driver_claim': False,
            'pending_team_claim': False,
        }

    from .models import DriverClaim
    from teams.models import TeamClaim

    user_roles = get_non_organizer_roles(user)
    keys = {role['key'] for role in user_roles}
    active_role = request.session.get('active_role') or ''
    if active_role not in keys:
        active_role = next(iter(keys), '') if len(keys) == 1 else ''

    return {
        'user_roles': user_roles,
        'user_roles_count': len(user_roles),
        'active_role_key': active_role,
        'has_pilot_role': ROLE_PILOT in keys,
        'has_manager_role': ROLE_MANAGER in keys,
        'has_reader_role': ROLE_READER in keys,
        'pending_driver_claim': (
            ROLE_PILOT not in keys
            and DriverClaim.objects.filter(user=user, status='pending').exists()
        ),
        'pending_team_claim': (
            ROLE_MANAGER not in keys
            and TeamClaim.objects.filter(user=user, status='pending').exists()
        ),
    }
