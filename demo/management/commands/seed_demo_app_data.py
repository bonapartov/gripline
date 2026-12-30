"""Демо-данные приложения SetupKart для демо-пилотов и демо-команд.

Копирует набор записей (карты, двигатели, трассы, сессии) демо-пилота 1
остальным демо-пилотам с новыми UUID и перепривязанными ссылками. Сессии
привязываются к карточке пилота и остаются видимыми команде. Для каждой
демо-команды без подтверждённого демо-пилота добавляет одного такого пилота,
чтобы раздел «Сессии» в кабинете команды показывал данные.

Команда идемпотентна: повторный запуск обновляет те же записи по
детерминированным UUID и не создаёт дублей.

Запуск:
    python manage.py seed_demo_app_data
"""
import copy
import json
import uuid
from datetime import datetime
from datetime import timezone as dt_timezone

from django.contrib.auth.models import User
from django.core.management.base import BaseCommand
from django.core.management.base import CommandError
from django.db import transaction
from django.utils import timezone

from accounts.models import DriverClaim
from teams.models import TeamManager
from website.models import AppSyncRecord
from website.models import Team
from website.models import TeamMembership
from website.models import Track


DEMO_EMAIL_DOMAIN = '@email.ru'
PILOT_COUNT = 10
TEAM_COUNT = 10
TABLES = ('karts', 'engines', 'tracks', 'sessions')


def _demo_pilot_email(number):
    return f'demo_pilot_{number}{DEMO_EMAIL_DOMAIN}'


def _copy_uuid(user_email, table, source_uuid):
    return str(uuid.uuid5(
        uuid.NAMESPACE_URL,
        f'gripline:demo-app:{user_email}:{table}:{source_uuid}',
    ))


def _started_at(data, fallback):
    if fallback:
        return fallback
    value = data.get('startedAt')
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        return datetime.fromtimestamp(value / 1000, tz=dt_timezone.utc)
    except (ValueError, OSError):
        return None


def _source_track_id(source_record, source_tracks):
    track_uuid = source_record.data.get('trackId') if source_record else None
    if not track_uuid:
        return None
    track_record = source_tracks.get(track_uuid)
    base_id = track_record.data.get('baseId') if track_record else None
    if isinstance(base_id, int) and Track.objects.filter(pk=base_id).exists():
        return base_id
    return None


class Command(BaseCommand):
    help = 'Загрузить демо-данные приложения всем демо-пилотам и подключить их к демо-командам'

    def handle(self, *args, **options):
        source_user = User.objects.filter(email=_demo_pilot_email(1)).first()
        if source_user is None:
            raise CommandError('Не найден demo_pilot_1@email.ru')
        source_records = list(
            AppSyncRecord.objects.filter(
                user=source_user, table__in=TABLES, deleted=False,
            ).order_by('table', 'pk')
        )
        if not source_records:
            raise CommandError(
                'У demo_pilot_1@email.ru нет данных приложения — копировать нечего.'
            )

        by_table = {table: [r for r in source_records if r.table == table] for table in TABLES}
        source_tracks = {r.uuid: r for r in by_table['tracks']}
        source_sessions = {r.pk: r for r in by_table['sessions']}

        stats = {
            'pilots': 0,
            'records_created': 0,
            'records_updated': 0,
            'sessions_linked': 0,
            'teams_linked': 0,
            'memberships_created': 0,
        }
        drivers_by_number = {}

        with transaction.atomic():
            for number in range(1, PILOT_COUNT + 1):
                email = _demo_pilot_email(number)
                user = User.objects.filter(email=email).first()
                if user is None:
                    continue
                driver_id = (
                    DriverClaim.objects.filter(
                        user=user, status='approved', driver__isnull=False,
                    ).values_list('driver_id', flat=True).first()
                )
                self._set_profile_flags(user)
                if driver_id:
                    drivers_by_number[number] = driver_id

                if user.pk == source_user.pk:
                    stats['sessions_linked'] += self._link_source_sessions(
                        source_sessions, source_tracks, driver_id,
                    )
                    stats['pilots'] += 1
                    continue

                created, updated = self._copy_records(
                    user, driver_id, by_table, source_tracks, source_sessions,
                )
                stats['pilots'] += 1
                stats['records_created'] += created
                stats['records_updated'] += updated
                stats['sessions_linked'] += len(by_table['sessions'])

            for number in range(1, TEAM_COUNT + 1):
                result = self._ensure_team_membership(number, drivers_by_number)
                if result == 'created':
                    stats['teams_linked'] += 1
                    stats['memberships_created'] += 1
                elif result == 'confirmed':
                    stats['teams_linked'] += 1

        self.stdout.write(self.style.SUCCESS(
            f"Демо-данные приложения: пилотов — {stats['pilots']}, "
            f"создано записей — {stats['records_created']}, "
            f"обновлено — {stats['records_updated']}, "
            f"сессий привязано — {stats['sessions_linked']}, "
            f"команд подключено — {stats['teams_linked']} "
            f"(новых членств — {stats['memberships_created']})."
        ))

    def _set_profile_flags(self, user):
        profile = getattr(user, 'profile', None)
        if profile is None:
            return
        fields = []
        if not profile.app_sessions_team:
            profile.app_sessions_team = True
            fields.append('app_sessions_team')
        if profile.app_sessions_public:
            profile.app_sessions_public = False
            fields.append('app_sessions_public')
        if fields:
            profile.save(update_fields=fields)

    def _link_source_sessions(self, source_sessions, source_tracks, driver_id):
        linked = 0
        for record in source_sessions.values():
            changed = []
            if record.driver_id != driver_id:
                record.driver_id = driver_id
                changed.append('driver_id')
            started = _started_at(record.data, record.started_at)
            if started and record.started_at != started:
                record.started_at = started
                changed.append('started_at')
            track_id = _source_track_id(record, source_tracks)
            if track_id and record.track_id != track_id:
                record.track_id = track_id
                changed.append('track_id')
            if not record.visible_to_team:
                record.visible_to_team = True
                changed.append('visible_to_team')
            if record.public:
                record.public = False
                changed.append('public')
            if changed:
                record.save(update_fields=changed)
            linked += 1
        return linked

    def _copy_records(self, user, driver_id, by_table, source_tracks, source_sessions):
        uuid_map = {
            (record.table, record.uuid): _copy_uuid(user.email, record.table, record.uuid)
            for table in TABLES
            for record in by_table[table]
        }
        now = timezone.now()
        created = updated = 0

        for table in TABLES:
            for source in by_table[table]:
                new_uuid = uuid_map[(table, source.uuid)]
                data = copy.deepcopy(source.data)
                data['id'] = new_uuid
                if table == 'karts' and data.get('engineId'):
                    data['engineId'] = uuid_map.get(
                        ('engines', data['engineId']), data['engineId'],
                    )
                elif table == 'sessions':
                    for field, ref_table in (
                        ('trackId', 'tracks'),
                        ('kartId', 'karts'),
                        ('engineId', 'engines'),
                    ):
                        value = data.get(field)
                        if value:
                            data[field] = uuid_map.get((ref_table, value), value)

                defaults = {
                    'data': data,
                    'schema_version': source.schema_version,
                    'client_updated_at': source.client_updated_at,
                    'deleted': source.deleted,
                    'server_updated_at': now,
                }
                if table == 'sessions':
                    source_session = source_sessions[source.pk]
                    defaults.update({
                        'driver_id': driver_id,
                        'track_id': _source_track_id(source_session, source_tracks),
                        'started_at': _started_at(data, source.started_at),
                        'visible_to_team': True,
                        'public': False,
                    })
                elif table == 'tracks':
                    defaults.update({
                        'driver_id': None,
                        'track_id': None,
                        'started_at': None,
                    })

                _, was_created = AppSyncRecord.objects.update_or_create(
                    user=user,
                    table=table,
                    uuid=new_uuid,
                    defaults=defaults,
                )
                if was_created:
                    created += 1
                else:
                    updated += 1
        return created, updated

    def _ensure_team_membership(self, number, drivers_by_number):
        team = Team.objects.filter(slug=f'demo-team-{number}').first()
        if team is None:
            return None
        manager = TeamManager.objects.filter(
            team=team, user__email=f'demo_team_{number}{DEMO_EMAIL_DOMAIN}',
            is_active=True,
        ).select_related('user').first()
        if manager is None:
            return None

        demo_driver_ids = list(drivers_by_number.values())
        if TeamMembership.objects.filter(
            team=team, driver_id__in=demo_driver_ids, is_active=True,
            confirmed_at__isnull=False,
        ).exists():
            return 'exists'

        driver_id = drivers_by_number.get(number) or (demo_driver_ids[0] if demo_driver_ids else None)
        if not driver_id:
            return None

        membership = (
            TeamMembership.objects.filter(team=team, driver_id=driver_id)
            .order_by('-is_active', '-pk').first()
        )
        if membership is None:
            membership = TeamMembership(team=team, driver_id=driver_id, is_active=True)
            membership.confirm(source='admin', note='Демо-данные приложения')
            membership.save()
            return 'created'
        if not membership.is_active or not membership.confirmed_at:
            membership.is_active = True
            if not membership.confirmed_at:
                membership.confirm(source='admin', note='Демо-данные приложения')
            membership.save(update_fields=[
                'is_active', 'confirmed_at', 'confirmed_by',
                'confirmation_source', 'confirmation_note',
            ])
            return 'confirmed'
        return 'exists'
