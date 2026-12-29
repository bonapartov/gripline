import pytest
from django.contrib.auth.models import User
from django.core import mail
from django.core.cache import cache
from django.test import Client
from django.utils import timezone
from wagtail.coreutils import get_supported_content_language_variant
from wagtail.models import Locale, Page, Site
from website.models import Subscription, SubscriptionNotification, SubscriptionSettings
from website.services.payments import create_subscription_payment, mark_payment_succeeded

@pytest.fixture
def env(db, settings):
    cache.clear()
    settings.EMAIL_BACKEND = 'django.core.mail.backends.locmem.EmailBackend'
    settings.BASE_URL = 'https://gripline.ru'
    settings.WAGTAIL_CACHE = False
    Locale.objects.get_or_create(language_code=get_supported_content_language_variant(settings.LANGUAGE_CODE))
    root = Page.add_root(title='Root', slug='root')
    Site.objects.create(hostname='testserver', root_page=root, is_default_site=True)
    return settings

@pytest.mark.django_db
def test_subscription_page_public(env, client):
    r = client.get('/subscription/')
    assert r.status_code == 200
    assert 'Оформить подписку' in r.content.decode() or 'Зарегистрироваться' in r.content.decode()

@pytest.mark.django_db
def test_subscription_checkout_and_account(env):
    user = User.objects.create_user('buyer@example.ru', email='buyer@example.ru', password='x')
    c = Client(); c.force_login(user)
    r = c.get('/subscription/account/')
    assert r.status_code == 200
    r = c.post('/subscription/checkout/')
    assert r.status_code == 302
    assert user.subscription_payments.filter(status='pending').exists()
    r = c.get('/subscription/account/')
    assert 'Ожидает оплаты' in r.content.decode()

@pytest.mark.django_db
def test_refresh_reminder_command(env):
    from django.core.management import call_command
    user = User.objects.create_user('rem@example.ru', email='rem@example.ru', password='x')
    sub = Subscription.objects.create(user=user, paid_until=timezone.now() + timezone.timedelta(days=3))
    call_command('subscription_reminders')
    assert SubscriptionNotification.objects.filter(user=user, kind='reminder', status='sent').exists()
    assert mail.outbox
    mail.outbox.clear()
    call_command('subscription_reminders')
    assert not mail.outbox


@pytest.mark.django_db
def test_emulate_pay_button_activates_subscription(env):
    user = User.objects.create_user('emu@example.ru', email='emu@example.ru', password='x')
    c = Client(); c.force_login(user)
    r = c.post('/subscription/checkout/')
    assert r.status_code == 302
    r = c.get('/subscription/account/')
    html = r.content.decode()
    assert 'Оплатить' in html

    r = c.post('/subscription/account/', {'action': 'emulate_pay'})
    assert r.status_code == 302
    payment = user.subscription_payments.order_by('-created_at').first()
    payment.refresh_from_db()
    assert payment.status == 'succeeded'
    assert payment.paid_at is not None
    assert user.subscription.is_active

    html = c.get('/subscription/account/').content.decode()
    assert 'Оплачено' in html
    assert 'Оплатить' not in html
