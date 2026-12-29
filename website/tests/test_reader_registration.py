"""Регистрация читателя через код подтверждения из письма."""

import re

import pytest
from django.contrib.auth.models import User
from django.core import mail
from django.core.cache import cache
from django.test import Client
from wagtail.coreutils import get_supported_content_language_variant
from wagtail.models import Locale
from wagtail.models import Page
from wagtail.models import Site

from accounts.models import ReaderEmailCode
from accounts.models import UserProfile


@pytest.fixture
def env(db, settings):
    cache.clear()
    settings.EMAIL_BACKEND = 'django.core.mail.backends.locmem.EmailBackend'
    settings.BASE_URL = 'https://gripline.ru'
    Locale.objects.get_or_create(
        language_code=get_supported_content_language_variant(settings.LANGUAGE_CODE)
    )
    root = Page.add_root(title='Root', slug='root')
    Site.objects.create(hostname='testserver', root_page=root, is_default_site=True)
    return settings


def _code_from_mail():
    assert mail.outbox, 'письмо с кодом не отправлено'
    html = mail.outbox[-1].alternatives[0][0]
    m = re.search(r'\b(\d{6})\b', html)
    assert m, 'код не найден в письме'
    return m.group(1)


@pytest.mark.django_db
def test_reader_register_code_flow(env, client):
    r = client.post('/accounts/register/reader/', {'email': 'reader@example.ru'})
    assert r.status_code == 302
    assert r['Location'] == '/accounts/register/reader/confirm/'
    assert ReaderEmailCode.objects.filter(email='reader@example.ru').exists()

    code = _code_from_mail()
    r = client.post('/accounts/register/reader/confirm/', {
        'code': code,
        'password1': 'StrongPass123',
        'password2': 'StrongPass123',
    })
    assert r.status_code == 302
    user = User.objects.get(email='reader@example.ru')
    assert user.profile.roles == ['reader']
    assert user.profile.email_verified is True
    assert client.session.get('_auth_user_id') == str(user.pk)


@pytest.mark.django_db
def test_reader_register_wrong_code(env, client):
    client.post('/accounts/register/reader/', {'email': 'wrong@example.ru'})
    r = client.post('/accounts/register/reader/confirm/', {
        'code': '000000',
        'password1': 'StrongPass123',
        'password2': 'StrongPass123',
    })
    assert r.status_code == 200
    assert not User.objects.filter(email='wrong@example.ru').exists()
    assert ReaderEmailCode.objects.get(email='wrong@example.ru').attempts == 1


@pytest.mark.django_db
def test_reader_register_existing_email(env, client):
    User.objects.create_user('exists@example.ru', email='exists@example.ru', password='x')
    r = client.post('/accounts/register/reader/', {'email': 'exists@example.ru'})
    assert r.status_code == 200
    assert 'уже есть аккаунт' in r.content.decode().lower()
