import pytest
from django.contrib.auth.models import User
from django.test import Client
from django.core.cache import cache
from wagtail.coreutils import get_supported_content_language_variant
from wagtail.models import Locale, Page, Site
from website.models import Payment, SubscriptionSettings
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
def test_payment_mark_succeeded_view_requires_permission(env):
    payment = create_subscription_payment(User.objects.create_user('u@example.ru', email='u@example.ru', password='x'))
    c = Client()
    r = c.get(f'/admin/subscription/payment/{payment.pk}/mark-succeeded/')
    assert r.status_code in (302, 403)  # аноним → логин; без прав → 403
    assert payment.__class__.objects.get(pk=payment.pk).status == 'pending'

@pytest.mark.django_db
def test_subscription_settings_admin_shows_reader_registration_toggle(env):
    staff = User.objects.create_superuser('admin-toggle@example.ru', email='admin-toggle@example.ru', password='x')
    cfg = SubscriptionSettings.get()
    c = Client(); c.force_login(staff)
    r = c.get(f'/admin/website/subscriptionsettings/edit/{cfg.pk}/')
    assert r.status_code == 200
    assert 'reader_registration_enabled' in r.content.decode()


@pytest.mark.django_db
def test_payment_mark_succeeded_view_works_for_staff(env):
    staff = User.objects.create_superuser('admin@example.ru', email='admin@example.ru', password='x')
    buyer = User.objects.create_user('b2@example.ru', email='b2@example.ru', password='x')
    payment = create_subscription_payment(buyer)
    c = Client(); c.force_login(staff)
    r = c.get(f'/admin/subscription/payment/{payment.pk}/mark-succeeded/')
    assert r.status_code == 200
    r = c.post(f'/admin/subscription/payment/{payment.pk}/mark-succeeded/')
    assert r.status_code == 302
    payment.refresh_from_db()
    assert payment.status == 'succeeded'
    assert buyer.subscription.is_active
