"""Регистрация читателя через код подтверждения из письма."""

import re

import pytest
from django.contrib.auth.models import User
from django.core import mail
from django.core.cache import cache
from django.test import Client
from django.urls import reverse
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
def test_reader_register_page_has_tabs_conditions_and_consents(env, client):
    r = client.get('/accounts/register/reader/?next=/news/')
    assert r.status_code == 200
    html = r.content.decode()
    assert 'data-auth-tab="login"' in html and 'data-auth-tab="register"' in html
    assert 'Регистрация' in html and 'Вход' in html
    # По умолчанию открыта вкладка регистрации, вход скрыт
    assert re.search(r'id="gl-auth-login"[^>]*\bhidden\b', html)
    assert not re.search(r'id="gl-auth-register"[^>]*\bhidden\b', html)
    # Условия пробного доступа с подставленными 24 ч / 3 статьи
    assert 'банковская карта не нужна' in html
    assert '24 ч' in html and '3' in html
    assert 'даётся только один раз' in html
    # Согласия и переключатель активации пробного доступа
    assert 'name="terms"' in html and 'name="newsletter"' in html
    # Согласие на рассылку отмечено по умолчанию
    assert 'name="newsletter" value="1" checked' in html
    assert '/legal/terms/' in html and '/legal/privacy/' in html
    assert 'name="trial_activation" value="now"' in html
    assert 'name="trial_activation" value="later"' in html
    assert 'Получить код' in html


@pytest.mark.django_db
def test_reader_register_newsletter_unchecked_stays_unchecked(env, client):
    """Галочка рассылки включена по умолчанию, но снятый выбор сохраняется
    при показе ошибки формы."""
    r = client.post('/accounts/register/reader/', {'email': 'bad', 'terms': '1'})
    assert r.status_code == 200
    html = r.content.decode()
    assert 'name="newsletter"' in html
    assert 'name="newsletter" value="1" checked' not in html


@pytest.mark.django_db
def test_reader_register_requires_terms(env, client):
    r = client.post('/accounts/register/reader/', {'email': 'noterms@example.ru'})
    assert r.status_code == 200
    assert not ReaderEmailCode.objects.filter(email='noterms@example.ru').exists()
    assert 'согласие' in r.content.decode().lower()


@pytest.mark.django_db
def test_reader_register_code_flow(env, client):
    r = client.post('/accounts/register/reader/', {'email': 'reader@example.ru', 'terms': '1'})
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
    assert user.profile.newsletter_opt_in is False
    assert client.session.get('_auth_user_id') == str(user.pk)


@pytest.mark.django_db
def test_reader_register_later_and_newsletter(env, client):
    r = client.post('/accounts/register/reader/', {
        'email': 'later@example.ru',
        'terms': '1',
        'newsletter': '1',
        'trial_activation': 'later',
        'next': '/news/',
    })
    assert r.status_code == 302
    code = _code_from_mail()
    r = client.post('/accounts/register/reader/confirm/', {
        'code': code,
        'password1': 'StrongPass123',
        'password2': 'StrongPass123',
    })
    assert r.status_code == 302
    # «Позже» — не возвращаем к статье, ведём в личный кабинет подписки
    assert r['Location'] == reverse('subscription_account')
    user = User.objects.get(email='later@example.ru')
    assert user.profile.newsletter_opt_in is True


@pytest.mark.django_db
def test_reader_register_now_returns_to_article(env, client):
    r = client.post('/accounts/register/reader/', {
        'email': 'now@example.ru',
        'terms': '1',
        'trial_activation': 'now',
        'next': '/news/',
    })
    assert r.status_code == 302
    code = _code_from_mail()
    r = client.post('/accounts/register/reader/confirm/', {
        'code': code,
        'password1': 'StrongPass123',
        'password2': 'StrongPass123',
    })
    assert r.status_code == 302
    assert r['Location'] == '/news/'


@pytest.mark.django_db
def test_reader_register_wrong_code(env, client):
    client.post('/accounts/register/reader/', {'email': 'wrong@example.ru', 'terms': '1'})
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
    r = client.post('/accounts/register/reader/', {'email': 'exists@example.ru', 'terms': '1'})
    assert r.status_code == 200
    html = r.content.decode()
    assert 'уже есть аккаунт' in html.lower()
    # Открывается вкладка входа с подставленным email
    assert 'id="gl-auth-login"' in html
    assert not re.search(r'id="gl-auth-login"[^>]*\bhidden\b', html)
    assert 'value="exists@example.ru"' in html


@pytest.mark.django_db
def test_reader_login_via_reader_page(env, client):
    user = User.objects.create_user('login@example.ru', email='login@example.ru', password='StrongPass123')
    r = client.post('/accounts/login/', {
        'email': 'login@example.ru',
        'password': 'wrong',
        'source': 'reader',
        'next': '/news/',
    })
    assert r.status_code == 200
    html = r.content.decode()
    assert 'Неверный email или пароль' in html
    assert 'id="gl-auth-login"' in html
    assert not re.search(r'id="gl-auth-login"[^>]*\bhidden\b', html)

    r = client.post('/accounts/login/', {
        'email': 'login@example.ru',
        'password': 'StrongPass123',
        'source': 'reader',
        'next': '/news/',
    })
    assert r.status_code == 302
    assert r['Location'] == '/news/'
    assert client.session.get('_auth_user_id') == str(user.pk)


@pytest.mark.django_db
def test_reader_register_login_tab_get(env, client):
    r = client.get('/accounts/register/reader/?tab=login&next=/news/')
    assert r.status_code == 200
    html = r.content.decode()
    assert not re.search(r'id="gl-auth-login"[^>]*\bhidden\b', html)
    assert re.search(r'id="gl-auth-register"[^>]*\bhidden\b', html)
