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
from website.models import SubscriptionSettings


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
    cfg = SubscriptionSettings.get()
    cfg.reader_registration_enabled = True
    cfg.save()
    return settings


def _code_from_mail():
    assert mail.outbox, 'письмо с кодом не отправлено'
    html = mail.outbox[-1].alternatives[0][0]
    m = re.search(r'\b(\d{6})\b', html)
    assert m, 'код не найден в письме'
    return m.group(1)


@pytest.mark.django_db
def test_reader_registration_disabled_hides_entry_points_and_blocks_flow(env, client):
    cfg = SubscriptionSettings.get()
    cfg.reader_registration_enabled = False
    cfg.save()

    login_html = client.get('/accounts/login/').content.decode()
    assert 'href="/accounts/register/reader/' not in login_html
    assert '<span>Читатель</span>' not in login_html

    r = client.get('/accounts/register/reader/')
    assert r.status_code == 302 and r['Location'] == reverse('accounts:login')
    r = client.post('/accounts/register/reader/', {'email': 'off@example.ru', 'terms': '1'})
    assert r.status_code == 302 and r['Location'] == reverse('accounts:login')
    assert not ReaderEmailCode.objects.filter(email='off@example.ru').exists()

    session = client.session
    session['reader_reg_email'] = 'off@example.ru'
    session.save()
    r = client.post('/accounts/register/reader/confirm/', {
        'code': '123456', 'password1': 'StrongPass123', 'password2': 'StrongPass123',
    })
    assert r.status_code == 302 and r['Location'] == reverse('accounts:login')
    assert not User.objects.filter(email='off@example.ru').exists()

    sub_html = client.get('/subscription/').content.decode()
    assert 'href="/accounts/register/reader/' not in sub_html
    assert 'Войти' in sub_html


@pytest.mark.django_db
def test_reader_registration_toggle_shows_entry_points_when_enabled(env, client):
    cfg = SubscriptionSettings.get()
    assert cfg.reader_registration_enabled is True
    login_html = client.get('/accounts/login/').content.decode()
    assert 'href="/accounts/register/reader/' in login_html
    assert '<span>Читатель</span>' in login_html
    assert client.get('/accounts/register/reader/').status_code == 200


@pytest.mark.django_db
def test_reader_registration_toggle_is_exposed_in_admin(env):
    from website.models import SubscriptionSettings as Model
    from website.wagtail_hooks import SubscriptionSettingsAdmin
    assert 'reader_registration_enabled' in SubscriptionSettingsAdmin.list_display
    assert Model._meta.get_field('reader_registration_enabled').default is False


@pytest.mark.django_db
def test_reader_register_page_has_conditions_and_consents(env, client):
    r = client.get('/accounts/register/reader/?next=/news/')
    assert r.status_code == 200
    html = r.content.decode()
    # Отдельного окна входа на странице регистрации больше нет — только регистрация читателя
    assert 'data-auth-tab="login"' not in html
    assert 'gl-auth-login' not in html
    assert 'Уже есть аккаунт?' in html
    assert '/accounts/login/' in html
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
    # Даём ссылку в единое окно входа с подставленным email
    assert 'href="/accounts/login/?email=exists%40example.ru"' in html
    assert 'gl-auth-login' not in html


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
    assert 'Вход в Gripline' in html
    assert 'name="email"' in html and 'value="login@example.ru"' in html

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
    assert r.status_code == 302
    assert r['Location'] == '/accounts/login/?source=reader&next=%2Fnews%2F'
    r = client.get(r['Location'])
    assert r.status_code == 200
    assert 'Вход в Gripline' in r.content.decode()
