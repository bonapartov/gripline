import pytest
from django.contrib.auth.models import User
from django.core import mail
from django.core.cache import cache
from django.template.loader import render_to_string
from django.test import Client
from django.test import override_settings
from django.utils import timezone
from wagtail.coreutils import get_supported_content_language_variant
from wagtail.models import Locale, Page, Site
from website.models import Subscription, SubscriptionNotification, SubscriptionSettings
from website.newsletter import unsubscribe_url
from website.services.payments import create_subscription_payment, mark_payment_succeeded
from website.services.subscriptions import free_trial_state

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
    html = r.content.decode()
    assert 'Войти' in html
    assert 'href="/accounts/register/reader/' not in html

@pytest.mark.django_db
def test_demo_readonly_blocks_post_requests(env):
    from demo.models import DemoSlot
    user = User.objects.create_user('demo-block@email.ru', email='demo-block@email.ru', password='x')
    DemoSlot.objects.create(slot_type='pilot', slot_number=1, user=user)
    c = Client(); c.force_login(user)

    r = c.post('/subscription/trial/', {'action': 'activate', 'next': '/accounts/profile/'})
    assert r.status_code == 403
    user.profile.refresh_from_db()
    assert user.profile.free_trial_started_at is None

    r = c.post('/subscription/checkout/')
    assert r.status_code == 403
    assert not user.subscription_payments.exists()

    r = c.post('/subscription/account/', {'action': 'set_newsletter', 'newsletter': '1'})
    assert r.status_code == 403
    user.profile.refresh_from_db()
    assert user.profile.newsletter_opt_in is False

    r = c.post(
        '/subscription/trial/', {'action': 'activate'},
        HTTP_X_REQUESTED_WITH='XMLHttpRequest', HTTP_ACCEPT='application/json',
    )
    assert r.status_code == 403
    assert r.json()['demo_readonly'] is True

    # Форма без AJAX: редирект без дополнительного демо-уведомления —
    # в интерфейсе остаётся только верхний баннер.
    r = c.post(
        '/subscription/checkout/',
        HTTP_REFERER='http://testserver/subscription/',
    )
    assert r.status_code == 302
    html = c.get(r['Location']).content.decode()
    assert 'gl-demo-banner' in html
    assert 'Демо-режим: можно смотреть разделы' not in html


@pytest.mark.django_db
def test_demo_user_login_page_has_no_demo_notice_and_wrong_password(env):
    from demo.models import DemoSlot
    real = User.objects.create_user('real-login@example.ru', email='real-login@example.ru', password='real-pass-123')
    demo = User.objects.create_user('demo-login@email.ru', email='demo-login@email.ru', password='x')
    DemoSlot.objects.create(slot_type='pilot', slot_number=2, user=demo)
    c = Client(); c.force_login(demo)

    html = c.get('/accounts/login/').content.decode()
    assert 'gl-demo-banner' not in html
    assert 'Демо-режим' not in html

    r = c.post('/accounts/login/', {'email': real.email, 'password': 'wrong-password'})
    assert r.status_code == 200
    body = r.content.decode()
    assert 'Неверный email или пароль' in body
    assert 'Демо-режим' not in body


@pytest.mark.django_db
def test_demo_user_login_as_real_releases_slot(env):
    from demo.models import DemoSlot
    real = User.objects.create_user('real-switch@example.ru', email='real-switch@example.ru', password='real-pass-123')
    real.profile.email_verified = True
    real.profile.save()
    demo = User.objects.create_user('demo-switch@email.ru', email='demo-switch@email.ru', password='x')
    slot = DemoSlot.objects.create(
        slot_type='pilot', slot_number=3, user=demo,
        is_occupied=True, occupied_until=timezone.now() + timezone.timedelta(hours=2),
    )
    c = Client(); c.force_login(demo)
    r = c.post('/accounts/login/', {'email': real.email, 'password': 'real-pass-123'})
    assert r.status_code == 302
    assert int(c.session['_auth_user_id']) == real.pk
    slot.refresh_from_db()
    assert slot.is_occupied is False
    assert slot.occupied_until is None


@pytest.mark.django_db
def test_demo_subscription_page_and_banner(env):
    from demo.models import DemoSlot
    user = User.objects.create_user('demo-view@email.ru', email='demo-view@email.ru', password='x')
    DemoSlot.objects.create(slot_type='team', slot_number=1, user=user)
    c = Client(); c.force_login(user)
    html = c.get('/subscription/').content.decode()
    assert 'В демо-режиме' not in html
    assert 'action="/subscription/checkout/"' not in html
    assert 'gl-demo-banner' in html
    assert 'Демо-режим.' in html
    assert 'name="trial_toggle"' not in html

    # У обычного пользователя баннера нет
    regular = User.objects.create_user('regular-view@example.ru', email='regular-view@example.ru', password='x')
    c2 = Client(); c2.force_login(regular)
    regular_html = c2.get('/subscription/').content.decode()
    assert 'gl-demo-banner' not in regular_html
    assert 'action="/subscription/checkout/"' in regular_html


@pytest.mark.django_db
def test_demo_logout_releases_slot(env):
    from demo.models import DemoSlot
    user = User.objects.create_user('demo-logout@email.ru', email='demo-logout@email.ru', password='x')
    slot = DemoSlot.objects.create(
        slot_type='organizer', slot_number=1, user=user,
        is_occupied=True, occupied_until=timezone.now() + timezone.timedelta(hours=2),
    )
    c = Client(); c.force_login(user)
    r = c.get('/accounts/logout/')
    assert r.status_code == 302
    slot.refresh_from_db()
    assert slot.is_occupied is False
    assert slot.occupied_until is None


@pytest.mark.django_db
def test_subscription_page_authenticated_shows_checkout(env):
    user = User.objects.create_user('subpage@example.ru', email='subpage@example.ru', password='x')
    c = Client(); c.force_login(user)
    r = c.get('/subscription/')
    assert r.status_code == 200
    html = r.content.decode()
    assert 'Оформить подписку' in html
    assert 'Зарегистрироваться' not in html


@pytest.mark.django_db
@override_settings(WAGTAIL_CACHE=True)
def test_subscription_page_not_cached(env):
    """Персональная страница подписки не должна кэшироваться браузером:
    иначе после входа показывается гостевая версия с кнопками входа."""
    r = Client().get('/subscription/')
    assert r.status_code == 200
    assert 'no-cache' in (r.get('Cache-Control') or '')
    assert r.get('X-Wagtail-Cache') == 'skip'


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
    html = r.content.decode()
    assert 'Ожидает оплаты' in html
    assert 'Оплатить' in html
    assert 'Оформить подписку' not in html

@pytest.mark.django_db
def test_refresh_reminder_command(env):
    from django.core.management import call_command
    user = User.objects.create_user('rem@example.ru', email='rem@example.ru', password='x')
    sub = Subscription.objects.create(user=user, paid_until=timezone.now() + timezone.timedelta(days=3))
    call_command('subscription_reminders')
    assert SubscriptionNotification.objects.filter(user=user, kind='reminder', status='sent').exists()
    assert mail.outbox
    html = mail.outbox[0].alternatives[0][0]
    text = mail.outbox[0].body
    assert 'Отписаться от рассылки' in html
    assert '/subscription/unsubscribe/' in html
    assert 'Отписаться от рассылки' in text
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


@pytest.mark.django_db
def test_promo_price_on_subscription_page_and_checkout(env):
    from decimal import Decimal
    from website.models import SubscriptionPromoSettings
    promo = SubscriptionPromoSettings.get()
    promo.discount_percent = 25
    promo.save()

    html = Client().get('/subscription/').content.decode()
    assert '<s class="gl-sub-price__old">4900 ₽</s>' in html
    assert '3675 ₽' in html
    assert 'Скидка 25%' in html

    user = User.objects.create_user('promo-buyer@example.ru', email='promo-buyer@example.ru', password='x')
    c = Client(); c.force_login(user)
    r = c.post('/subscription/checkout/')
    assert r.status_code == 302
    payment = user.subscription_payments.order_by('-created_at').first()
    assert payment.amount == Decimal('3675')
    assert 'Скидка 25%' in payment.description


@pytest.mark.django_db
def test_promo_price_in_cabinet_block(env):
    from decimal import Decimal
    from website.models import SubscriptionPromoSettings
    from website.services.pricing import get_subscription_price
    promo = SubscriptionPromoSettings.get()
    promo.discount_amount = Decimal('1000.00')
    promo.save()

    user = User.objects.create_user('promo-cab@example.ru', email='promo-cab@example.ru', password='x')
    html = render_to_string('website/_subscription_cabinet_block.html', {
        'subscription_settings': SubscriptionSettings.get(),
        'subscription_price': get_subscription_price(),
        'user_subscription': None,
        'user_subscription_active': False,
        'user_free_trial': free_trial_state(user),
    })
    assert '<s class="gl-cab-sub__old">4900 ₽</s>' in html
    assert '3900 ₽' in html
    assert 'Скидка 20,4%' in html
    assert 'Скидка 1000 ₽' not in html


@pytest.mark.django_db
@pytest.mark.parametrize('model_name', [
    'SubscriptionSettings', 'SubscriptionPromoSettings', 'PaywallOfferSettings',
])
def test_subscription_settings_save_clears_wagtail_cache(env, monkeypatch, model_name):
    from website import models
    obj = getattr(models, model_name).get()
    calls = []
    monkeypatch.setattr('wagtailcache.cache.clear_cache', lambda urls=None: calls.append(urls))
    obj.save()
    assert calls


@pytest.mark.django_db
def test_promo_price_amount_calculates_percent_and_crosses_full_price(env):
    from decimal import Decimal
    from website.models import SubscriptionPromoSettings
    from website.services.pricing import get_subscription_price
    promo = SubscriptionPromoSettings.get()
    promo.old_price = None
    promo.discount_percent = None
    promo.discount_amount = Decimal('1000.00')
    promo.save()

    price = get_subscription_price()
    assert price.final_price == Decimal('3900')
    assert price.old_price == Decimal('4900')
    assert price.has_discount is True
    assert price.discount_label == 'Скидка 20,4%'

    # Ровная скидка суммой: 2450 из 4900 — это ровно 50%
    promo.discount_amount = Decimal('2450.00')
    promo.save()
    price = get_subscription_price()
    assert price.final_price == Decimal('2450')
    assert price.discount_label == 'Скидка 50%'


@pytest.mark.django_db
def test_newsletter_toggle_on_account_page(env):
    user = User.objects.create_user('news@example.ru', email='news@example.ru', password='x')
    c = Client(); c.force_login(user)
    html = c.get('/subscription/account/').content.decode()
    assert 'id="newsletter"' in html
    assert 'name="newsletter"' in html
    assert 'name="newsletter" value="1" checked' not in html

    r = c.post('/subscription/account/', {'action': 'set_newsletter', 'newsletter': '1'})
    assert r.status_code == 302
    assert r['Location'].endswith('/subscription/account/#newsletter')
    user.profile.refresh_from_db()
    assert user.profile.newsletter_opt_in is True
    html = c.get('/subscription/account/').content.decode()
    assert 'name="newsletter" value="1" checked' in html

    c.post('/subscription/account/', {'action': 'set_newsletter'})
    user.profile.refresh_from_db()
    assert user.profile.newsletter_opt_in is False


@pytest.mark.django_db
def test_cancel_subscription_disables_auto_renew_and_keeps_access(env):
    user = User.objects.create_user('cancel@example.ru', email='cancel@example.ru', password='x')
    sub = Subscription.objects.create(
        user=user, paid_until=timezone.now() + timezone.timedelta(days=10),
    )
    c = Client(); c.force_login(user)
    html = c.get('/subscription/account/').content.decode()
    assert 'Отменить подписку' in html

    r = c.post('/subscription/account/', {'action': 'disable_auto_renew'})
    assert r.status_code == 302
    sub.refresh_from_db()
    assert sub.auto_renew is False
    assert sub.is_active

    html = c.get('/subscription/account/').content.decode()
    assert 'Подписка отменена' in html
    assert 'Включить автопродление' in html
    assert 'Отменить подписку' not in html


@pytest.mark.django_db
def test_newsletter_unsubscribe_link_flow(env):
    user = User.objects.create_user('unsub@example.ru', email='unsub@example.ru', password='x')
    user.profile.newsletter_opt_in = True
    user.profile.save(update_fields=['newsletter_opt_in', 'updated_at'])
    url = unsubscribe_url(user)
    assert url.startswith('https://gripline.ru/subscription/unsubscribe/')
    path = url[len('https://gripline.ru'):]
    c = Client()
    r = c.get(path)
    assert r.status_code == 200
    assert 'Отписаться от рассылки' in r.content.decode()

    r = c.post(path)
    assert r.status_code == 200
    user.profile.refresh_from_db()
    assert user.profile.newsletter_opt_in is False
    assert 'Вы отписались от рассылки' in r.content.decode()

    r = c.get('/subscription/unsubscribe/bad-token/')
    assert r.status_code == 400
    assert 'недействительна' in r.content.decode()


@pytest.mark.django_db
def test_reader_sees_my_subscription_in_navbar(env):
    user = User.objects.create_user('reader-nav@example.ru', email='reader-nav@example.ru', password='x')
    user.profile.roles = ['reader']
    user.profile.save(update_fields=['roles', 'updated_at'])
    c = Client(); c.force_login(user)
    html = c.get('/subscription/account/').content.decode()
    assert 'Моя подписка' in html
    assert 'href="/subscription/account/"' in html
    assert 'href="/accounts/profile/"' not in html


@pytest.mark.django_db
def test_subscription_cabinet_block_shows_trial_and_subscribe(env):
    cfg = SubscriptionSettings.get()
    user = User.objects.create_user('cab@example.ru', email='cab@example.ru', password='x')
    html = render_to_string('website/_subscription_cabinet_block.html', {
        'subscription_settings': cfg,
        'user_subscription': None,
        'user_subscription_active': False,
        'user_free_trial': free_trial_state(user),
    })
    assert 'Подписка' in html
    assert 'Бесплатный пробный доступ' in html
    assert '24 ч' in html
    assert 'Оформить подписку' in html
    assert '/subscription/' in html
    assert 'name="trial_toggle"' in html
    assert '/subscription/trial/' in html

    sub = Subscription.objects.create(
        user=user, paid_until=timezone.now() + timezone.timedelta(days=10),
    )
    html = render_to_string('website/_subscription_cabinet_block.html', {
        'subscription_settings': cfg,
        'user_subscription': sub,
        'user_subscription_active': True,
        'user_free_trial': free_trial_state(user),
    })
    assert 'Активна' in html
    assert 'Оплачено до' in html
    assert 'Моя подписка' in html
    assert 'Оформить подписку' not in html


@pytest.mark.django_db
def test_trial_toggle_activate_and_disable(env):
    user = User.objects.create_user('toggler@example.ru', email='toggler@example.ru', password='x')
    c = Client(); c.force_login(user)

    r = c.post('/subscription/trial/', {'action': 'activate', 'next': '/accounts/profile/'})
    assert r.status_code == 302
    assert r['Location'] == '/accounts/profile/'
    user.profile.refresh_from_db()
    assert user.profile.free_trial_started_at is not None
    state = free_trial_state(user)
    assert state['started'] and state['active']

    html = render_to_string('website/_subscription_cabinet_block.html', {
        'subscription_settings': SubscriptionSettings.get(),
        'user_subscription': None,
        'user_subscription_active': False,
        'user_free_trial': state,
    })
    assert 'name="trial_toggle"' in html
    assert 'Пробный доступ активен' in html

    r = c.post('/subscription/trial/', {'action': 'disable', 'next': '/accounts/profile/'})
    assert r.status_code == 302
    user.profile.refresh_from_db()
    assert user.profile.free_trial_started_at is None
    assert not free_trial_state(user)['started']
