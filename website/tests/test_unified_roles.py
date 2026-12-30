"""Единое окно входа, выбор кабинета и добавление ролей к одному аккаунту."""

import pytest
from django.contrib.auth.models import User
from django.urls import reverse
from django.utils import timezone
from wagtail.coreutils import get_supported_content_language_variant
from wagtail.models import Locale
from wagtail.models import Page
from wagtail.models import Site

from accounts.models import DriverClaim
from accounts.models import UserProfile
from accounts.roles import get_non_organizer_roles
from teams.models import TeamClaim
from teams.models import TeamManager
from website.models import Driver
from website.models import Team


@pytest.fixture
def env(db, settings):
    settings.WAGTAIL_CACHE = False
    Locale.objects.get_or_create(
        language_code=get_supported_content_language_variant(settings.LANGUAGE_CODE)
    )
    root = Page.add_root(title='Root', slug='root')
    Site.objects.create(hostname='testserver', root_page=root, is_default_site=True)
    return settings


def make_user(email, password='StrongPass123'):
    return User.objects.create_user(email, email=email, password=password)


def make_reader(email):
    user = make_user(email)
    user.profile.roles = ['reader']
    user.profile.save()
    return user


def make_pilot(email, slug='pilot-one'):
    user = make_user(email)
    driver = Driver.objects.create(first_name='Иван', last_name='Петров', slug=slug)
    DriverClaim.objects.create(
        user=user, driver=driver,
        requested_first_name='Иван', requested_last_name='Петров',
        status='approved',
    )
    return user, driver


def make_manager(email, team_name='Команда', team_slug='komanda'):
    user = make_user(email)
    team = Team.objects.create(name=team_name, slug=team_slug)
    TeamManager.objects.create(user=user, team=team, role='captain', is_active=True)
    return user, team


def login(client, email, password='StrongPass123', **extra):
    return client.post('/accounts/login/', {'email': email, 'password': password}, **extra)


@pytest.mark.django_db
def test_unified_login_one_role_redirects_to_its_cabinet(env, client):
    pilot, _ = make_pilot('pilot-login@example.ru')
    r = login(client, pilot.email)
    assert r.status_code == 302
    assert r['Location'] == reverse('accounts:profile')
    assert client.session['active_role'] == 'pilot'

    reader = make_reader('reader-login@example.ru')
    c = client.__class__()
    r = login(c, reader.email)
    assert r.status_code == 302 and r['Location'] == reverse('subscription_account')
    assert c.session['active_role'] == 'reader'

    manager, _ = make_manager('manager-login@example.ru', team_name='Альфа', team_slug='alfa')
    c = client.__class__()
    r = login(c, manager.email)
    assert r.status_code == 302 and r['Location'] == reverse('teams:dashboard')
    assert c.session['active_role'] == 'manager'


@pytest.mark.django_db
def test_unified_login_multiple_roles_shows_chooser_and_switch_bar(env, client):
    reader = make_reader('multi@example.ru')
    driver = Driver.objects.create(first_name='Иван', last_name='Петров', slug='multi-pilot')
    DriverClaim.objects.create(
        user=reader, driver=driver,
        requested_first_name='Иван', requested_last_name='Петров', status='approved',
    )
    team = Team.objects.create(name='Мульти', slug='multi')
    TeamManager.objects.create(user=reader, team=team, role='captain', is_active=True)

    r = login(client, reader.email)
    assert r.status_code == 302
    assert r['Location'] == reverse('accounts:role_switch')
    assert 'active_role' not in client.session

    page = client.get('/accounts/role-switch/')
    assert page.status_code == 200
    html = page.content.decode()
    assert 'Пилот' in html and 'Руководитель команды' in html and 'Читатель' in html

    r = client.post('/accounts/role-switch/', {'role': 'reader', 'next': '/news/'})
    assert r.status_code == 302 and r['Location'] == '/news/'
    assert client.session['active_role'] == 'reader'

    account = client.get('/subscription/account/')
    assert account.status_code == 200
    account_html = account.content.decode()
    assert 'Другие кабинеты:' in account_html
    assert 'name="role" value="pilot"' in account_html
    assert 'name="role" value="manager"' in account_html
    assert 'name="role" value="reader"' not in account_html


@pytest.mark.django_db
def test_unified_login_organizer_goes_to_organizer_dashboard(env, client):
    from organizers.models import OrganizerProfile
    user = make_user('organizer-login@example.ru')
    OrganizerProfile.objects.create(user=user, status='active')
    r = login(client, user.email)
    assert r.status_code == 302
    assert r['Location'] == reverse('organizers:dashboard')
    assert 'active_role' not in client.session


@pytest.mark.django_db
def test_unified_login_demo_block_is_collapsed_by_default(env, client):
    html = client.get('/accounts/login/').content.decode()
    assert '<details class="gl-login-section gl-login-demo">' in html
    assert 'Заглянуть в личные кабинеты' in html
    assert 'gl-login-demo__arrow' in html
    assert 'Демо-пилот' in html


@pytest.mark.django_db
def test_unified_login_wrong_password_only_shows_error(env, client):
    make_reader('wrong@example.ru')
    r = login(client, 'wrong@example.ru', 'bad-password')
    assert r.status_code == 200
    html = r.content.decode()
    assert 'Неверный email или пароль' in html
    assert 'Демо-режим' not in html
    assert 'Вход в Gripline' in html


@pytest.mark.django_db
def test_unified_login_legacy_duplicate_email_picks_by_password_and_chooser(env, client):
    first = make_user('dup@example.ru', password='SamePass123')
    first.profile.roles = ['reader']
    first.profile.save()
    second = User.objects.create_user('dup-second', email='dup@example.ru', password='SamePass123')
    second.profile.roles = ['reader']
    second.profile.save()

    c = client.__class__()
    r = login(c, 'dup@example.ru', 'SamePass123')
    assert r.status_code == 302
    assert r['Location'] == '/accounts/login/choose-account/'
    page = c.get('/accounts/login/choose-account/')
    assert page.status_code == 200
    assert 'Выберите аккаунт' in page.content.decode()
    r = c.post('/accounts/login/choose-account/', {'user_id': second.pk})
    assert r.status_code == 302
    assert int(c.session['_auth_user_id']) == second.pk


@pytest.mark.django_db
def test_reader_adds_pilot_role_manual_approval_keeps_reader(env, client):
    user = make_reader('reader-to-pilot@example.ru')
    client.force_login(user)
    html = client.get('/subscription/account/').content.decode()
    assert 'Стать пилотом' in html
    assert 'Стать руководителем команды' in html

    r = client.post('/accounts/add-role/pilot/', {
        'first_name': 'Новый', 'last_name': 'Пилот', 'city': 'Москва',
    })
    assert r.status_code == 302
    assert r['Location'] == reverse('subscription_account')
    claim = DriverClaim.objects.get(user=user, status='pending')
    assert claim.driver is None
    assert 'Заявка на роль пилота на рассмотрении' in client.get('/subscription/account/').content.decode()

    claim.status = 'approved'
    claim.save()
    profile = UserProfile.objects.get(user=user)
    assert 'reader' in profile.roles and 'pilot' in profile.roles
    assert {'pilot', 'reader'} <= {role['key'] for role in get_non_organizer_roles(user)}


@pytest.mark.django_db
def test_reader_adds_team_role_manual_approval_keeps_reader(env, client):
    user = make_reader('reader-to-team@example.ru')
    client.force_login(user)
    r = client.post('/teams/add-role/', {'team_name': 'Новая команда'})
    assert r.status_code == 302
    assert r['Location'] == reverse('subscription_account')
    claim = TeamClaim.objects.get(user=user, status='pending')
    assert 'Заявка на роль руководителя команды на рассмотрении' in client.get('/subscription/account/').content.decode()

    claim.team = Team.objects.create(name='Новая команда', slug='novaya-komanda')
    claim.status = 'approved'
    claim.save()
    profile = UserProfile.objects.get(user=user)
    assert 'reader' in profile.roles and 'manager' in profile.roles
    assert TeamManager.objects.filter(user=user, team=claim.team, is_active=True).exists()


@pytest.mark.django_db
def test_pilot_adds_team_role_and_manager_adds_pilot_role(env, client):
    pilot, _ = make_pilot('pilot-manager@example.ru')
    client.force_login(pilot)
    r = client.post('/teams/add-role/', {'team_name': 'Пилотская команда'})
    assert r.status_code == 302 and r['Location'] == reverse('accounts:profile')
    assert TeamClaim.objects.filter(user=pilot, status='pending').exists()

    manager, _ = make_manager('manager-pilot@example.ru', team_name='Команда 2', team_slug='komanda-2')
    c = client.__class__()
    c.force_login(manager)
    r = c.post('/accounts/add-role/pilot/', {
        'first_name': 'Второй', 'last_name': 'Пилот', 'city': 'Казань',
    })
    assert r.status_code == 302 and r['Location'] == reverse('teams:dashboard')
    assert DriverClaim.objects.filter(user=manager, status='pending').exists()
