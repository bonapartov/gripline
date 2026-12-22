"""Синхронизация сессий приложения и сессии в ЛК (17.10.2026, этап 2)."""
import json
import secrets

import pytest
from django.contrib.auth.models import User
from django.core.cache import cache
from django.utils import timezone

from teams.models import TeamManager
from website.models import AppDeviceToken
from website.models import AppSyncRecord
from website.models import AppSyncRecordVersion
from website.models import Driver
from website.models import Team
from website.models import TeamMembership
from website.models import Track
from website.setupkart.auth import TOKEN_PREFIX
from website.setupkart.auth import _hash


PUSH = '/api/setupkart/sync/push/'
PULL = '/api/setupkart/sync/pull/'


@pytest.fixture(autouse=True)
def env(db, settings):
    cache.clear()
    settings.WAGTAIL_CACHE = False
    from django.conf import settings as dj
    from wagtail.coreutils import get_supported_content_language_variant
    from wagtail.models import Locale
    from wagtail.models import Page
    from wagtail.models import Site
    Locale.objects.get_or_create(language_code=get_supported_content_language_variant(dj.LANGUAGE_CODE))
    Site.objects.create(hostname='testserver', root_page=Page.add_root(title='Root', slug='root'), is_default_site=True)


def make_user(email, driver=None):
    user = User.objects.create_user(username=email, email=email, password='x', first_name='Иван', last_name='Петров')
    profile = user.profile
    profile.email_verified = True
    profile.save()
    if driver:
        from accounts.models import DriverClaim
        DriverClaim.objects.create(user=user, driver=driver, status='approved')
    return user


def token_for(user):
    token = TOKEN_PREFIX + secrets.token_urlsafe(16)
    AppDeviceToken.objects.create(user=user, key_hash=_hash(token))
    return {'HTTP_AUTHORIZATION': f'Bearer {token}'}


def session_row(uuid='s1', updated=1000, driver_id=None, track='t1', draft=False, deleted=None, name='Тренировка'):
    setup = {'driver': 'Иван Петров', 'engine_category': 'Rotax Senior', 'main_jet': '122',
             'pressure.fl.cold': 0.55, 'laps': [61000, 60500]}
    if driver_id:
        setup['driver_id'] = driver_id
    return {'id': uuid, 'kartId': 'k1', 'engineId': 'e1', 'trackId': track, 'startedAt': 1760000000000,
            'name': name, 'setupJson': json.dumps(setup), 'bestTimeMs': 60500, 'isDraft': draft,
            'updatedAt': updated, 'createdAt': 1, 'deletedAt': deleted, 'profileVersion': 1, 'isFavorite': False}


def push(client, auth, **tables):
    return client.post(PUSH, json.dumps({'schema_version': 9, 'tables': tables}), content_type='application/json', **auth)


def push_v3(client, auth, revisions=None, **tables):
    body = {'protocol_version': 3, 'schema_version': 9, 'tables': tables}
    if revisions is not None:
        body['revisions'] = revisions
    return client.post(PUSH, json.dumps(body), content_type='application/json', **auth)


def test_push_and_pull_roundtrip(client):
    track = Track.objects.create(name='Ижорец')
    user = make_user('a@example.com')
    auth = token_for(user)
    r = push(client, auth, karts=[{'id': 'k1', 'name': 'Tony', 'updatedAt': 5}],
             tracks=[{'id': 't1', 'name': 'Ижорец', 'source': 'base', 'baseId': track.pk, 'updatedAt': 5}],
             sessions=[session_row()])
    assert r.json() == {'accepted': 3, 'skipped': 0}
    rec = AppSyncRecord.objects.get(table='sessions')
    assert rec.track_id == track.pk and rec.started_at is not None
    data = client.get(PULL, **auth).json()
    assert [x['row']['id'] for x in data['tables']['sessions']] == ['s1']
    assert data['more'] is False
    again = client.get(PULL, {'since': data['cursor']}, **auth).json()
    assert all(not v for v in again['tables'].values())


def test_newer_wins_older_ignored_history_kept(client):
    user = make_user('a@example.com')
    auth = token_for(user)
    push(client, auth, sessions=[session_row(updated=1000, name='A')])
    assert push(client, auth, sessions=[session_row(updated=900, name='old')]).json()['skipped'] == 1
    assert push(client, auth, sessions=[session_row(updated=2000, name='B')]).json()['accepted'] == 1
    rec = AppSyncRecord.objects.get()
    assert rec.data['name'] == 'B'
    assert AppSyncRecordVersion.objects.get(record=rec).data['name'] == 'A'


def test_push_v2_acknowledges_every_record(client, monkeypatch):
    from website.setupkart import sync
    auth = token_for(make_user('ack@example.com'))
    push(client, auth, sessions=[session_row('same'), session_row('newer', updated=2000)])
    monkeypatch.setattr(sync, 'MAX_RECORDS', 3)
    rows = [session_row('same'), session_row('newer', updated=900),
            session_row('draft', draft=True), session_row('saved'), session_row('limit')]
    response = client.post(PUSH, json.dumps({'protocol_version': 2, 'schema_version': 9,
        'tables': {'sessions': rows}}), content_type='application/json', **auth)
    data = response.json()
    assert data['accepted'] == 1 and data['skipped'] == 4
    assert [(a['id'], a['status']) for a in data['results']] == [
        ('same', 'unchanged'), ('newer', 'server_newer'), ('draft', 'rejected'),
        ('saved', 'accepted'), ('limit', 'rejected')]
    assert data['results'][2]['reason'] == 'draft'
    assert data['results'][4]['reason'] == 'record_limit'
    assert all(a['table'] == 'sessions' and a['updated_at'] == r['updatedAt']
               for a, r in zip(data['results'], rows))
    assert all('revision' not in a for a in data['results'])


def test_push_v2_retry_after_lost_response_is_acknowledged(client):
    auth = token_for(make_user('retry@example.com'))
    body = {'protocol_version': 2, 'schema_version': 9, 'tables': {'sessions': [session_row()]}}
    for status in ['accepted', 'unchanged']:
        data = client.post(PUSH, json.dumps(body), content_type='application/json', **auth).json()
        assert data['results'][0]['status'] == status
    assert AppSyncRecord.objects.count() == 1
    assert not AppSyncRecordVersion.objects.exists()


def test_older_client_cannot_overwrite_newer_schema(client):
    auth = token_for(make_user('schema@example.com'))
    body = {'protocol_version': 2, 'schema_version': 10,
            'tables': {'sessions': [session_row(updated=1000)]}}
    assert client.post(PUSH, json.dumps(body), content_type='application/json', **auth).status_code == 200
    body['schema_version'] = 9
    body['tables']['sessions'][0]['updatedAt'] = 2000
    data = client.post(PUSH, json.dumps(body), content_type='application/json', **auth).json()
    assert data['results'][0]['reason'] == 'newer_schema'
    assert AppSyncRecord.objects.get().schema_version == 10


def test_revision_starts_at_one_and_grows_with_pull(client):
    auth = token_for(make_user('rev@example.com'))
    push(client, auth, sessions=[session_row(updated=1000, name='A')])
    item = client.get(PULL, **auth).json()['tables']['sessions'][0]
    assert item['revision'] == 1

    push(client, auth, sessions=[session_row(updated=2000, name='B')])
    item = client.get(PULL, **auth).json()['tables']['sessions'][0]
    assert item['revision'] == 2
    assert AppSyncRecord.objects.get().server_revision == 2


def test_v3_matching_base_revision_is_accepted(client):
    auth = token_for(make_user('v3@example.com'))
    push(client, auth, sessions=[session_row(updated=1000, name='A')])
    data = push_v3(client, auth, revisions={'sessions|s1': 1},
                   sessions=[session_row(updated=2000, name='B')]).json()
    assert data['protocol_version'] == 3
    assert data['accepted'] == 1 and data['skipped'] == 0
    assert data['results'] == [{'table': 'sessions', 'id': 's1', 'updated_at': 2000,
                                'status': 'accepted', 'revision': 2}]
    record = AppSyncRecord.objects.get()
    assert record.data['name'] == 'B' and record.server_revision == 2


def test_v3_stale_base_revision_returns_conflict_without_overwrite(client):
    auth = token_for(make_user('conflict@example.com'))
    push(client, auth, sessions=[session_row(updated=1000, name='A')])
    push_v3(client, auth, revisions={'sessions|s1': 1},
            sessions=[session_row(updated=2000, name='B')])
    data = push_v3(client, auth, revisions={'sessions|s1': 1},
                   sessions=[session_row(updated=3000, name='C')]).json()
    assert data['accepted'] == 0 and data['skipped'] == 1
    receipt = data['results'][0]
    assert receipt['status'] == 'conflict' and receipt['revision'] == 2
    assert receipt['row']['name'] == 'B' and receipt['row']['updatedAt'] == 2000
    record = AppSyncRecord.objects.get()
    assert (record.data['name'], record.server_revision) == ('B', 2)
    # Конфликт не создаёт ещё одну версию: сохранена только вытесненная правка A.
    assert [v.data['name'] for v in AppSyncRecordVersion.objects.filter(record=record)] == ['A']


def test_v3_conflict_can_be_resolved_with_current_revision(client):
    auth = token_for(make_user('resolve@example.com'))
    push(client, auth, sessions=[session_row(updated=1000, name='A')])
    push_v3(client, auth, revisions={'sessions|s1': 1},
            sessions=[session_row(updated=2000, name='B')])
    conflict = push_v3(client, auth, revisions={'sessions|s1': 1},
                       sessions=[session_row(updated=3000, name='C')]).json()['results'][0]
    assert conflict['status'] == 'conflict'
    data = push_v3(client, auth, revisions={'sessions|s1': conflict['revision']},
                   sessions=[session_row(updated=3000, name='C')]).json()
    assert data['results'][0]['status'] == 'accepted'
    assert data['results'][0]['revision'] == 3
    assert AppSyncRecord.objects.get().data['name'] == 'C'


def test_v3_retry_with_lost_response_is_unchanged(client):
    auth = token_for(make_user('lost@example.com'))
    push(client, auth, sessions=[session_row(updated=1000, name='A')])
    row = session_row(updated=2000, name='B')
    first = push_v3(client, auth, revisions={'sessions|s1': 1}, sessions=[row]).json()
    assert first['results'][0]['status'] == 'accepted'
    again = push_v3(client, auth, revisions={'sessions|s1': 1}, sessions=[row]).json()
    assert again['results'][0]['status'] == 'unchanged'
    assert again['results'][0]['revision'] == 2
    record = AppSyncRecord.objects.get()
    assert record.server_revision == 2
    assert AppSyncRecordVersion.objects.filter(record=record).count() == 1


def test_v3_without_base_revision_keeps_timestamp_rule(client):
    auth = token_for(make_user('migrate@example.com'))
    push(client, auth, sessions=[session_row(updated=2000, name='server')])
    older = push_v3(client, auth, sessions=[session_row(updated=1000, name='old')]).json()
    assert older['results'][0]['status'] == 'server_newer'
    assert older['results'][0]['revision'] == 1
    newer = push_v3(client, auth, sessions=[session_row(updated=3000, name='new')]).json()
    assert newer['results'][0]['status'] == 'accepted'
    assert newer['results'][0]['revision'] == 2
    assert AppSyncRecord.objects.get().data['name'] == 'new'


def test_v3_matching_revision_does_not_roll_back_newer_timestamp(client):
    auth = token_for(make_user('rollback@example.com'))
    push(client, auth, sessions=[session_row(updated=2000, name='server')])
    data = push_v3(client, auth, revisions={'sessions|s1': 1},
                   sessions=[session_row(updated=1000, name='old')]).json()
    assert data['results'][0]['status'] == 'server_newer'
    assert data['results'][0]['revision'] == 1
    assert AppSyncRecord.objects.get().data['name'] == 'server'


def test_v3_delete_conflicts_with_newer_server_edit(client):
    auth = token_for(make_user('delete@example.com'))
    push(client, auth, sessions=[session_row(updated=1000, name='A')])
    push_v3(client, auth, revisions={'sessions|s1': 1},
            sessions=[session_row(updated=2000, name='B')])
    data = push_v3(client, auth, revisions={'sessions|s1': 1},
                   sessions=[session_row(updated=3000, name='A', deleted=1000)]).json()
    assert data['results'][0]['status'] == 'conflict'
    assert data['results'][0]['row']['name'] == 'B'
    assert data['results'][0]['row'].get('deletedAt') is None
    assert not AppSyncRecord.objects.get().deleted


def test_v3_edit_conflicts_with_newer_server_delete(client):
    auth = token_for(make_user('tombstone@example.com'))
    push(client, auth, sessions=[session_row(updated=1000, name='A')])
    push_v3(client, auth, revisions={'sessions|s1': 1},
            sessions=[session_row(updated=2000, name='A', deleted=2000)])
    data = push_v3(client, auth, revisions={'sessions|s1': 1},
                   sessions=[session_row(updated=3000, name='B')]).json()
    assert data['results'][0]['status'] == 'conflict'
    assert data['results'][0]['row']['deletedAt'] == 2000
    record = AppSyncRecord.objects.get()
    assert record.deleted and record.data['name'] == 'A'
    # Надгробие тоже уходит в pull с ревизией.
    item = client.get(PULL, **auth).json()['tables']['sessions'][0]
    assert (item['revision'], item['row']['deletedAt']) == (2, 2000)


def test_v3_new_record_ignores_base_and_starts_at_revision_one(client):
    auth = token_for(make_user('new@example.com'))
    data = push_v3(client, auth, revisions={'sessions|fresh': 7},
                   sessions=[session_row('fresh')]).json()
    assert data['results'][0] == {'table': 'sessions', 'id': 'fresh', 'updated_at': 1000,
                                  'status': 'accepted', 'revision': 1}


def test_v3_revisions_must_be_an_object(client):
    auth = token_for(make_user('badrev@example.com'))
    body = {'protocol_version': 3, 'schema_version': 9, 'tables': {}, 'revisions': []}
    response = client.post(PUSH, json.dumps(body), content_type='application/json', **auth)
    assert response.status_code == 400
    assert response.json() == {'error': 'bad_request'}


def test_drafts_not_synced_and_deleted_marked(client):
    user = make_user('a@example.com')
    auth = token_for(user)
    assert push(client, auth, sessions=[session_row(draft=True)]).json()['skipped'] == 1
    push(client, auth, sessions=[session_row(deleted=5)])
    assert AppSyncRecord.objects.get().deleted


def test_driver_only_own_or_team_roster(client):
    me = Driver.objects.create(first_name='Иван', last_name='Петров')
    mate = Driver.objects.create(first_name='Анна', last_name='Сидорова')
    stranger = Driver.objects.create(first_name='Чужой', last_name='Пилот')
    user = make_user('a@example.com', driver=me)
    team = Team.objects.create(name='Гонщики')
    TeamManager.objects.create(user=user, team=team)
    TeamMembership.objects.create(driver=mate, team=team,
                                  confirmed_at=timezone.now(), confirmation_source='legacy')
    auth = token_for(user)
    push(client, auth, sessions=[session_row('s1', driver_id=me.pk), session_row('s2', driver_id=mate.pk),
                                 session_row('s3', driver_id=stranger.pk)])
    got = dict(AppSyncRecord.objects.values_list('uuid', 'driver_id'))
    assert got == {'s1': me.pk, 's2': mate.pk, 's3': None}


def test_unconfirmed_team_member_is_not_allowed_driver(client):
    me = Driver.objects.create(first_name='Иван', last_name='Петров')
    mate = Driver.objects.create(first_name='Анна', last_name='Сидорова')
    user = make_user('a@example.com', driver=me)
    team = Team.objects.create(name='Гонщики')
    TeamManager.objects.create(user=user, team=team)
    TeamMembership.objects.create(driver=mate, team=team)          # активно, но не подтверждено
    push(client, token_for(user), sessions=[session_row('s1', driver_id=mate.pk)])
    assert AppSyncRecord.objects.get(uuid='s1').driver_id is None


def test_users_isolated(client):
    a, b = make_user('a@example.com'), make_user('b@example.com')
    push(client, token_for(a), sessions=[session_row()])
    assert client.get(PULL, **token_for(b)).json()['tables']['sessions'] == []
    assert client.post(PUSH, '{}', content_type='application/json').status_code == 401


def test_pull_pagination(client, monkeypatch):
    from website.setupkart import sync
    monkeypatch.setattr(sync, 'PULL_LIMIT', 2)
    user = make_user('a@example.com')
    auth = token_for(user)
    push(client, auth, sessions=[session_row(f's{i}') for i in range(5)])
    seen, since = [], ''
    for _ in range(5):
        data = client.get(PULL, {'since': since} if since else {}, **auth).json()
        seen += [x['row']['id'] for x in data['tables']['sessions']]
        since = data['cursor']
        if not data['more']:
            break
    assert sorted(seen) == [f's{i}' for i in range(5)]


def _team_setup():
    pilot_driver = Driver.objects.create(first_name='Анна', last_name='Сидорова')
    pilot = make_user('pilot@example.com', driver=pilot_driver)
    manager = make_user('manager@example.com')
    team = Team.objects.create(name='Гонщики')
    TeamManager.objects.create(user=manager, team=team)
    TeamMembership.objects.create(driver=pilot_driver, team=team,
                                  confirmed_at=timezone.now(), confirmation_source='legacy')
    return pilot, pilot_driver, manager


def test_lk_own_list_and_detail(client):
    pilot, driver, _ = _team_setup()
    push(client, token_for(pilot), sessions=[session_row(driver_id=driver.pk)])
    client.force_login(pilot)
    page = client.get('/accounts/app-sessions/').content.decode()
    assert 'Тренировка' in page and 'Тр' in page
    detail = client.get('/accounts/app-sessions/s1/').content.decode()
    assert 'Главный жиклёр' in detail and '122' in detail
    assert 'ПЛ хол.: 0.55' in detail
    assert '2 кр., лучший 1:00.500' in detail


def test_team_sees_pilot_sessions_unless_hidden(client):
    pilot, driver, manager = _team_setup()
    push(client, token_for(pilot), sessions=[session_row('s1', driver_id=driver.pk), session_row('s2', driver_id=driver.pk)])
    client.force_login(manager)
    assert client.get('/accounts/app-sessions/s1/').status_code == 200
    # пилот скрыл одну сессию
    client.force_login(pilot)
    client.post('/accounts/app-sessions/s2/visibility/', {'public': ''})
    client.force_login(manager)
    assert client.get('/accounts/app-sessions/s2/').status_code == 404
    page = client.get('/teams/app-sessions/').content.decode()
    assert '/accounts/app-sessions/s1/' in page and '/accounts/app-sessions/s2/' not in page
    # пилот выключил показ команде целиком
    client.force_login(pilot)
    client.post('/accounts/app-sessions/', {'public': ''})
    client.force_login(manager)
    assert client.get('/accounts/app-sessions/s1/').status_code == 404


def test_left_team_hides_sessions(client):
    pilot, driver, manager = _team_setup()
    push(client, token_for(pilot), sessions=[session_row(driver_id=driver.pk)])
    TeamMembership.objects.filter(driver=driver).update(is_active=False)
    client.force_login(manager)
    assert client.get('/accounts/app-sessions/s1/').status_code == 404


def test_stranger_cannot_open_or_change(client):
    pilot, driver, _ = _team_setup()
    push(client, token_for(pilot), sessions=[session_row(driver_id=driver.pk)])
    other = make_user('other@example.com')
    client.force_login(other)
    assert client.get('/accounts/app-sessions/s1/').status_code == 404
    assert client.post('/accounts/app-sessions/s1/visibility/', {'team': '1'}).status_code == 404


# ───── Этап 4: этап по протоколу, аналитика, сравнение, страница пилота ─────

def _event_with_result(driver, track, day, position=3, best=59800):
    """Этап на трассе [track] в день [day] с результатом пилота в протоколе."""
    import datetime

    from django.utils import timezone as tz
    from wagtail.models import Page

    from website.models import EventOccurrence
    from website.models import EventPage
    from website.models import RaceClass
    from website.models import RaceClassResultGroup
    from website.models import RaceResult
    root = Page.objects.get(depth=1)
    event = root.add_child(instance=EventPage(title='1 этап', slug='stage-1', track=track))
    start = tz.make_aware(datetime.datetime.combine(day, datetime.time(9)))
    EventOccurrence.objects.create(event=event, start=start, end=start + datetime.timedelta(hours=8))
    klass = RaceClass.objects.create(name='Rotax Senior')
    group = RaceClassResultGroup.objects.create(page=event, race_class=klass)
    RaceResult.objects.create(group=group, driver=driver, position=position, best_lap_ms=best)
    return event


def test_session_on_race_day_shows_protocol_result(client):
    import datetime
    track = Track.objects.create(name='Ижорец')
    pilot, driver, _ = _team_setup()
    auth = token_for(pilot)
    row = session_row(driver_id=driver.pk)
    day = datetime.datetime.fromtimestamp(row['startedAt'] / 1000).date()
    _event_with_result(driver, track, day)
    push(client, auth, tracks=[{'id': 't1', 'name': 'Ижорец', 'source': 'base', 'baseId': track.pk, 'updatedAt': 5}],
         sessions=[row])
    client.force_login(pilot)
    page = client.get('/accounts/app-sessions/s1/').content.decode()
    assert 'В этот день — этап' in page and '3 место' in page and '59.800' in page
    assert '1 этап' in client.get('/accounts/app-sessions/').content.decode()


def test_analytics_and_compare_pages(client):
    pilot, driver, _ = _team_setup()
    auth = token_for(pilot)
    rows = []
    for i, (jet, best) in enumerate([(120, 61000), (122, 60500), (124, 60900)]):
        r = session_row(f's{i}', driver_id=driver.pk, name=f'Заезд {i}')
        setup = json.loads(r['setupJson'])
        setup['main_jet'] = str(jet)
        r['setupJson'] = json.dumps(setup)
        r['bestTimeMs'] = best
        r['startedAt'] += i * 3600_000
        rows.append(r)
    push(client, auth, sessions=rows)
    client.force_login(pilot)
    page = client.get('/accounts/app-sessions/analytics/', {'x': 'main_jet'}).content.decode()
    assert 'glSessScatterData' in page and 'Главный жиклёр' in page
    assert 'Главный жиклёр: 120 → 122' in page  # «что меняли → что дало»
    cmp = client.get('/accounts/app-sessions/compare/', {'a': 's0', 'b': 's1'}).content.decode()
    assert 'class="gl-sess-diff"' in cmp and '120' in cmp and '122' in cmp
    # чужую сессию сравнить нельзя
    other = make_user('x@example.com')
    client.force_login(other)
    assert 'class="gl-sess-diff"' not in client.get('/accounts/app-sessions/compare/', {'a': 's0', 'b': 's1'}).content.decode()


def test_public_trainings_only_when_pilot_allows():
    from django.test import Client

    from website.setupkart.public import training_sessions
    client = Client()
    pilot, driver, manager = _team_setup()
    push(client, token_for(pilot), sessions=[session_row('own', driver_id=driver.pk)])
    push(client, token_for(manager), sessions=[session_row('by-manager', driver_id=driver.pk)])
    assert training_sessions(driver) == []
    AppSyncRecord.objects.update(public=True)
    assert training_sessions(driver) == [], 'общее разрешение выключено'
    from accounts.models import UserProfile
    UserProfile.objects.filter(user=pilot).update(app_sessions_public=True)
    got = training_sessions(driver)
    assert len(got) == 1 and got[0]['best'] == '1:00.500', 'сессия менеджера на страницу пилота не попадает'


def test_trainings_never_reach_rating_data():
    """Рейтинг считается только по протоколам: загрузчик аналитики не знает о сессиях приложения."""
    import inspect

    from analytics.core import data_loader
    src = inspect.getsource(data_loader)
    assert 'AppSyncRecord' not in src and 'app_sessions' not in src


def test_driver_page_shows_public_trainings(client):
    from accounts.models import UserProfile
    pilot, driver, _ = _team_setup()
    push(client, token_for(pilot), sessions=[session_row(driver_id=driver.pk)])
    AppSyncRecord.objects.update(public=True)
    UserProfile.objects.filter(user=pilot).update(app_sessions_public=True)
    page = client.get(driver.get_absolute_url())
    assert page.status_code == 200
    html = page.content.decode()
    assert 'Тренировки' in html and '1:00.500' in html
    assert 'Главный жиклёр' not in html, 'настройки карта на публичной странице не показываются'
