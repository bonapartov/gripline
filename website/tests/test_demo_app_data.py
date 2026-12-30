"""Заполнение демо-пилотов и демо-команд данными приложения SetupKart."""
import json

import pytest
from django.contrib.auth.models import User
from django.core.management import call_command
from django.utils import timezone

from accounts.models import DriverClaim
from teams.models import TeamManager
from website.models import AppSyncRecord
from website.models import Driver
from website.models import Team
from website.models import TeamMembership
from website.models import Track
from website.setupkart.session_views import team_sessions_qs


pytestmark = pytest.mark.django_db


def _pilot(number):
    email = f'demo_pilot_{number}@email.ru'
    user = User.objects.create_user(email, email, 'x')
    driver = Driver.objects.create(
        first_name=f'Пилот{number}', last_name='Демо', slug=f'demo-pilot-{number}',
    )
    DriverClaim.objects.create(
        user=user, driver=driver, status='approved',
        requested_first_name=f'Пилот{number}', requested_last_name='Демо',
    )
    return user, driver


def _template_records(user, track):
    now = timezone.now()
    base = {
        'user': user, 'schema_version': 9, 'client_updated_at': 1000,
        'server_updated_at': now,
    }
    AppSyncRecord.objects.create(
        table='engines', uuid='e1',
        data={'id': 'e1', 'name': 'Мой двигатель', 'updatedAt': 1000}, **base,
    )
    AppSyncRecord.objects.create(
        table='karts', uuid='k1',
        data={'id': 'k1', 'name': 'Мой карт', 'engineId': 'e1', 'updatedAt': 1000}, **base,
    )
    AppSyncRecord.objects.create(
        table='tracks', uuid='t1',
        data={'id': 't1', 'name': 'Трасса', 'baseId': track.pk, 'updatedAt': 1000}, **base,
    )
    return AppSyncRecord.objects.create(
        table='sessions', uuid='s1',
        data={
            'id': 's1', 'name': 'Заезд', 'trackId': 't1', 'kartId': 'k1',
            'engineId': 'e1', 'startedAt': 1791744531000, 'bestTimeMs': 61000,
            'setupJson': json.dumps({'engine_category': 'RM Mini'}),
            'updatedAt': 1000,
        },
        started_at=now, visible_to_team=True, public=False, **base,
    )


def test_seed_demo_app_data_copies_to_pilots_and_links_team():
    pilot1, driver1 = _pilot(1)
    pilot2, driver2 = _pilot(2)
    track = Track.objects.create(name='Трасса')
    template = _template_records(pilot1, track)

    team = Team.objects.create(name='Демо Команда 1', slug='demo-team-1')
    manager = User.objects.create_user('demo_team_1@email.ru', 'demo_team_1@email.ru', 'x')
    TeamManager.objects.create(user=manager, team=team, is_active=True, role='captain')

    call_command('seed_demo_app_data', verbosity=0)

    template.refresh_from_db()
    assert template.driver_id == driver1.pk
    assert template.track_id == track.pk

    copied = AppSyncRecord.objects.filter(user=pilot2)
    assert copied.count() == 4
    copied_session = copied.get(table='sessions')
    assert copied_session.driver_id == driver2.pk
    assert copied_session.track_id == track.pk
    assert copied_session.visible_to_team is True
    assert copied_session.data['id'] != 's1'
    copied_track = copied.get(table='tracks')
    copied_kart = copied.get(table='karts')
    copied_engine = copied.get(table='engines')
    assert copied_session.data['trackId'] == copied_track.uuid
    assert copied_session.data['kartId'] == copied_kart.uuid
    assert copied_session.data['engineId'] == copied_engine.uuid
    assert copied_kart.data['engineId'] == copied_engine.uuid
    assert copied_session.uuid != template.uuid

    membership = TeamMembership.objects.get(team=team, driver=driver1)
    assert membership.is_active and membership.confirmed_at is not None
    assert team_sessions_qs(manager).filter(table='sessions').count() == 1

    call_command('seed_demo_app_data', verbosity=0)
    assert AppSyncRecord.objects.filter(user=pilot2).count() == 4
    assert TeamMembership.objects.filter(team=team, is_active=True).count() == 1


def test_seed_demo_app_data_keeps_existing_team_pilot():
    pilot1, _ = _pilot(1)
    pilot10, driver10 = _pilot(10)
    track = Track.objects.create(name='Трасса')
    _template_records(pilot1, track)
    team = Team.objects.create(name='Демо Команда 1', slug='demo-team-1')
    manager = User.objects.create_user('demo_team_1@email.ru', 'demo_team_1@email.ru', 'x')
    TeamManager.objects.create(user=manager, team=team, is_active=True, role='captain')
    membership = TeamMembership(team=team, driver=driver10, is_active=True)
    membership.confirm(source='invitation')
    membership.save()

    call_command('seed_demo_app_data', verbosity=0)

    assert TeamMembership.objects.filter(team=team, is_active=True).count() == 1
    assert TeamMembership.objects.get(team=team, driver=driver10).confirmed_at is not None
    assert team_sessions_qs(manager).filter(table='sessions').count() == 1
