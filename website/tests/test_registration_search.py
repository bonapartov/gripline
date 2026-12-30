"""Поиск и выбор пилота/команды из базы на страницах регистрации."""

import pytest
from django.contrib.auth.models import User
from django.contrib.auth.tokens import default_token_generator
from django.test import Client
from django.urls import reverse
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode
from wagtail.coreutils import get_supported_content_language_variant
from wagtail.models import Locale
from wagtail.models import Page
from wagtail.models import Site

from accounts.models import DriverClaim
from teams.models import TeamClaim
from website.models import Driver
from website.models import Team


@pytest.fixture
def env(db, settings):
    settings.WAGTAIL_CACHE = False
    settings.EMAIL_BACKEND = 'django.core.mail.backends.locmem.EmailBackend'
    settings.BASE_URL = 'http://testserver'
    Locale.objects.get_or_create(
        language_code=get_supported_content_language_variant(settings.LANGUAGE_CODE)
    )
    root = Page.add_root(title='Root', slug='root')
    Site.objects.create(hostname='testserver', root_page=root, is_default_site=True)
    return settings


def verify_link(kind, user):
    uid = urlsafe_base64_encode(force_bytes(user.pk))
    token = default_token_generator.make_token(user)
    if kind == 'pilot':
        return reverse('accounts:verify_email', args=[uid, token])
    return reverse('teams:team_verify_email', args=[uid, token])


@pytest.mark.django_db
def test_driver_and_team_search_apis(env, client):
    driver = Driver.objects.create(first_name='Иван', last_name='Петров', city='Москва', slug='ivan-petrov')
    Driver.objects.create(first_name='Иван', last_name='Демо', city='Сочи', slug='demo-pilot-1')
    team = Team.objects.create(name='Команда Мечты', city='Казань', slug='komanda-mechty')

    r = client.get('/accounts/api/drivers-search/', {'q': 'Иван'})
    assert r.status_code == 200
    items = r.json()['results']
    assert len(items) == 1
    assert items[0]['id'] == driver.pk
    assert items[0]['first_name'] == 'Иван'
    assert items[0]['last_name'] == 'Петров'

    r = client.get('/accounts/api/teams-search/', {'q': 'Мечты'})
    assert r.status_code == 200
    items = r.json()['results']
    assert items and items[0]['id'] == team.pk
    assert items[0]['name'] == 'Команда Мечты'
    assert items[0]['city'] == 'Казань'


@pytest.mark.django_db
def test_registration_pages_have_live_search(env, client):
    html = client.get('/accounts/register/').content.decode()
    assert 'id="pilotSearchInput"' in html
    assert 'id="pilotSearchResults"' in html
    assert 'name="driver_id"' in html
    assert '/accounts/api/drivers-search/' in html

    html = client.get('/teams/register/').content.decode()
    assert 'id="teamSearchResults"' in html
    assert 'name="team_id"' in html
    assert '/accounts/api/teams-search/' in html


@pytest.mark.django_db
def test_pilot_registration_selected_driver_creates_claim_after_verify(env, client):
    driver = Driver.objects.create(first_name='Иван', last_name='Петров', city='Москва', slug='ivan-petrov')
    r = client.post('/accounts/register/', {
        'email': 'pilot-search@example.ru',
        'first_name': 'Иван', 'last_name': 'Петров', 'city': 'Москва',
        'password1': 'StrongPass123', 'password2': 'StrongPass123',
        'driver_id': driver.pk,
    })
    assert r.status_code == 302
    user = User.objects.get(email='pilot-search@example.ru')
    user.profile.refresh_from_db()
    assert user.profile.pending_driver_id == driver.pk

    r = client.get(verify_link('pilot', user))
    assert r.status_code == 302 and r['Location'] == reverse('accounts:login')
    claim = DriverClaim.objects.get(user=user)
    assert claim.status == 'pending' and claim.driver_id == driver.pk
    user.profile.refresh_from_db()
    assert user.profile.pending_driver_id is None


@pytest.mark.django_db
def test_team_registration_selected_team_creates_claim_after_verify(env, client):
    team = Team.objects.create(name='Команда Мечты', city='Казань', slug='komanda-mechty')
    r = client.post('/teams/register/', {
        'email': 'team-search@example.ru',
        'team_name': 'Команда Мечты',
        'password1': 'StrongPass123', 'password2': 'StrongPass123',
        'team_id': team.pk,
    })
    assert r.status_code == 302
    user = User.objects.get(email='team-search@example.ru')
    user.profile.refresh_from_db()
    assert user.profile.pending_team_id == team.pk

    r = client.get(verify_link('team', user))
    assert r.status_code == 302 and r['Location'] == reverse('teams:login')
    claim = TeamClaim.objects.get(user=user)
    assert claim.status == 'pending' and claim.team_id == team.pk
    user.profile.refresh_from_db()
    assert user.profile.pending_team_id is None
    assert user.profile.pending_team_name == ''
