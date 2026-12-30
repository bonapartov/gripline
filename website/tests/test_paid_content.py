import pytest
from django.contrib.auth.models import User
from django.test import Client
from django.utils import timezone
from wagtail.coreutils import get_supported_content_language_variant
from wagtail.models import Locale
from wagtail.models import Page
from wagtail.models import Site

from website.models import ArticleIndexPage
from website.models import ArticlePage
from website.models import Subscription
from website.models import SubscriptionNotification
from website.services.payments import create_subscription_payment
from website.services.payments import mark_payment_succeeded
from website.services.subscriptions import has_active_subscription


@pytest.fixture
def site(db, settings):
    settings.EMAIL_BACKEND = 'django.core.mail.backends.locmem.EmailBackend'
    settings.BASE_URL = 'https://gripline.ru'
    Locale.objects.get_or_create(
        language_code=get_supported_content_language_variant(settings.LANGUAGE_CODE)
    )
    root = Page.add_root(title='Root', slug='root')
    Site.objects.create(hostname='testserver', root_page=root, is_default_site=True)
    from website.models import SubscriptionSettings
    cfg = SubscriptionSettings.get()
    cfg.reader_registration_enabled = True
    cfg.save()
    return root


def _article(parent, slug='paid-article', is_paid=True, marker=True):
    blocks = [{'type': 'markdown', 'value': 'ОТКРЫТАЯ ЧАСТЬ АНОНСА'}]
    if marker:
        blocks.append({'type': 'paywall', 'value': None})
    blocks.append({'type': 'markdown', 'value': 'ЗАКРЫТАЯ ЧАСТЬ ТЕКСТА'})
    page = ArticlePage(title='Платная статья', slug=slug, is_paid=is_paid, body=blocks)
    parent.add_child(instance=page)
    page.save_revision().publish()
    return page


def _index(root, slug='news-index'):
    idx = ArticleIndexPage(title='Новости', slug=slug)
    root.add_child(instance=idx)
    idx.save_revision().publish()
    return idx


@pytest.mark.django_db
def test_anonymous_does_not_see_closed_text(site, client):
    idx = _index(site)
    article = _article(idx)
    resp = client.get(article.url)
    assert resp.status_code == 200
    html = resp.content.decode()
    assert 'ОТКРЫТАЯ ЧАСТЬ АНОНСА' in html
    assert 'ЗАКРЫТАЯ ЧАСТЬ ТЕКСТА' not in html


@pytest.mark.django_db
def test_subscriber_sees_full_article(site):
    idx = _index(site)
    article = _article(idx)
    user = User.objects.create_user('sub@example.ru', password='x')
    Subscription.objects.create(
        user=user, paid_until=timezone.now() + timezone.timedelta(days=30)
    )
    client = Client()
    client.force_login(user)
    html = client.get(article.url).content.decode()
    assert 'ОТКРЫТАЯ ЧАСТЬ АНОНСА' in html
    assert 'ЗАКРЫТАЯ ЧАСТЬ ТЕКСТА' in html


@pytest.mark.django_db
def test_paid_without_marker_hides_all_body(site, client):
    idx = _index(site)
    article = _article(idx, marker=False)
    html = client.get(article.url).content.decode()
    assert 'ОТКРЫТАЯ ЧАСТЬ АНОНСА' not in html
    assert 'ЗАКРЫТАЯ ЧАСТЬ ТЕКСТА' not in html


@pytest.mark.django_db
def test_free_article_shows_all(site, client):
    idx = _index(site)
    article = _article(idx, is_paid=False)
    html = client.get(article.url).content.decode()
    assert 'ОТКРЫТАЯ ЧАСТЬ АНОНСА' in html
    assert 'ЗАКРЫТАЯ ЧАСТЬ ТЕКСТА' in html


@pytest.mark.django_db
def test_has_active_subscription():
    user = User.objects.create_user('s@example.ru', password='x')
    assert not has_active_subscription(user)
    sub = Subscription.objects.create(
        user=user, paid_until=timezone.now() + timezone.timedelta(days=1)
    )
    assert has_active_subscription(user)
    sub.paid_until = timezone.now() - timezone.timedelta(days=1)
    sub.save()
    assert not has_active_subscription(user)


@pytest.mark.django_db
def test_mark_payment_succeeded_activates_and_notifies(settings):
    settings.EMAIL_BACKEND = 'django.core.mail.backends.locmem.EmailBackend'
    settings.BASE_URL = 'https://gripline.ru'
    user = User.objects.create_user('p@example.ru', email='p@example.ru', password='x')
    payment = create_subscription_payment(user)
    assert payment.status == 'pending'
    mark_payment_succeeded(payment)
    payment.refresh_from_db()
    assert payment.status == 'succeeded'
    assert has_active_subscription(user)
    assert SubscriptionNotification.objects.filter(
        user=user, kind='payment_success', status='sent'
    ).exists()


@pytest.mark.django_db
def test_anonymous_cache_not_poisoned_by_subscriber(site, settings):
    """Сквозное правило проекта: wagtailcache не должен отдавать анониму
    полную версию, которую получил подписчик."""
    settings.WAGTAIL_CACHE = True
    from django.core.cache import cache
    cache.clear()
    idx = _index(site)
    article = _article(idx)
    user = User.objects.create_user('cached@example.ru', password='x')
    Subscription.objects.create(
        user=user, paid_until=timezone.now() + timezone.timedelta(days=30)
    )
    from django.test import Client
    sub_client = Client()
    sub_client.force_login(user)
    sub_html = sub_client.get(article.url).content.decode()
    assert 'ЗАКРЫТАЯ ЧАСТЬ ТЕКСТА' in sub_html

    anon_html = Client().get(article.url).content.decode()
    assert 'ОТКРЫТАЯ ЧАСТЬ АНОНСА' in anon_html
    assert 'ЗАКРЫТАЯ ЧАСТЬ ТЕКСТА' not in anon_html


@pytest.mark.django_db
def test_paid_article_jsonld_marks_paywalled(site):
    idx = _index(site)
    article = _article(idx)
    sd = article.specific.seo_struct_article_dict
    assert sd.get('isAccessibleForFree') is False
    assert sd.get('hasPart', {}).get('isAccessibleForFree') is False


@pytest.mark.django_db
def test_free_article_jsonld_not_paywalled(site):
    idx = _index(site)
    article = _article(idx, is_paid=False)
    sd = article.specific.seo_struct_article_dict
    assert 'isAccessibleForFree' not in sd


@pytest.mark.django_db
def test_search_result_does_not_leak_closed_text(site, client):
    idx = _index(site)
    _article(idx)
    resp = client.get('/search/?s=Платная')
    assert resp.status_code == 200
    html = resp.content.decode()
    assert 'ЗАКРЫТАЯ ЧАСТЬ ТЕКСТА' not in html


@pytest.mark.django_db
def test_anonymous_sees_two_card_offer_with_fade(site, client):
    idx = _index(site)
    article = _article(idx)
    html = client.get(article.url).content.decode()
    assert 'gl-article-body--cut' in html
    assert 'gl-article-fade' in html
    assert 'gl-offer' in html
    assert 'Бесплатно' in html and 'Войти или зарегистрироваться' in html
    assert 'Оформить подписку' in html
    assert 'Что входит' in html
    assert 'gl-offer__card--paid' in html
    # Кнопки двух блоков лежат в одинаковых строках сетки карточек
    assert html.count('class="gl-offer__action"') == 2


@pytest.mark.django_db
def test_paywall_hides_free_block_when_reader_registration_disabled(site, client):
    from website.models import SubscriptionSettings
    cfg = SubscriptionSettings.get()
    cfg.reader_registration_enabled = False
    cfg.save()
    idx = _index(site)
    article = _article(idx)
    html = client.get(article.url).content.decode()
    assert 'gl-offer__card--paid' in html
    assert 'Бесплатно' not in html
    assert 'Войти или зарегистрироваться' not in html
    assert html.count('class="gl-offer__action"') == 1


@pytest.mark.django_db
def test_demo_user_cannot_read_paid_article_even_with_subscription(site):
    from demo.models import DemoSlot
    from website.models import FreeArticleRead, Subscription
    idx = _index(site)
    article = _article(idx)
    user = User.objects.create_user('demo_pilot_test@email.ru', email='demo_pilot_test@email.ru', password='x')
    DemoSlot.objects.create(slot_type='pilot', slot_number=99, user=user)
    Subscription.objects.create(
        user=user, paid_until=timezone.now() + timezone.timedelta(days=30),
    )
    c = Client(); c.force_login(user)
    html = c.get(article.url).content.decode()
    assert 'ОТКРЫТАЯ ЧАСТЬ АНОНСА' in html
    assert 'ЗАКРЫТАЯ ЧАСТЬ ТЕКСТА' not in html
    assert 'В демо-режиме пробный доступ и подписка недоступны.' in html
    assert 'action="/subscription/checkout/"' not in html
    assert FreeArticleRead.objects.filter(user=user).count() == 0


@pytest.mark.django_db
def test_registered_user_free_trial_three_articles_24h(site):
    idx = _index(site)
    articles = [_article(idx, slug=f'paid-{i}') for i in range(4)]
    user = User.objects.create_user('trial@example.ru', email='trial@example.ru', password='x')
    c = Client(); c.force_login(user)

    for art in articles[:3]:
        html = c.get(art.url).content.decode()
        assert 'ЗАКРЫТАЯ ЧАСТЬ ТЕКСТА' in html, f'статья {art.slug} должна открыться бесплатно'

    from website.models import FreeArticleRead
    assert FreeArticleRead.objects.filter(user=user).count() == 3

    # 4-я статья — закрыта, показывается «использован»
    html = c.get(articles[3].url).content.decode()
    assert 'ЗАКРЫТАЯ ЧАСТЬ ТЕКСТА' not in html
    assert 'Пробный доступ использован' in html

    # Повторное открытие уже прочитанной статьи в окне — можно
    html = c.get(articles[0].url).content.decode()
    assert 'ЗАКРЫТАЯ ЧАСТЬ ТЕКСТА' in html


@pytest.mark.django_db
def test_free_trial_activation_from_cabinet_starts_window(site):
    idx = _index(site)
    a1 = _article(idx, slug='paid-cab-1')
    user = User.objects.create_user('cabstart@example.ru', email='cabstart@example.ru', password='x')
    c = Client(); c.force_login(user)

    # Активировали 25 часов назад — окно уже истекло, статья закрыта
    user.profile.free_trial_started_at = timezone.now() - timezone.timedelta(hours=25)
    user.profile.save(update_fields=['free_trial_started_at', 'updated_at'])
    html = c.get(a1.url).content.decode()
    assert 'ЗАКРЫТАЯ ЧАСТЬ ТЕКСТА' not in html

    # Активировали сейчас — статья открывается и расходует пробный доступ
    user.profile.free_trial_started_at = timezone.now()
    user.profile.save(update_fields=['free_trial_started_at', 'updated_at'])
    html = c.get(a1.url).content.decode()
    assert 'ЗАКРЫТАЯ ЧАСТЬ ТЕКСТА' in html
    from website.models import FreeArticleRead
    assert FreeArticleRead.objects.filter(user=user, article=a1).exists()


@pytest.mark.django_db
def test_free_trial_expires_after_24h(site):
    from website.models import FreeArticleRead
    idx = _index(site)
    a1 = _article(idx, slug='paid-e1')
    a2 = _article(idx, slug='paid-e2')
    user = User.objects.create_user('exp@example.ru', email='exp@example.ru', password='x')
    c = Client(); c.force_login(user)
    html = c.get(a1.url).content.decode()
    assert 'ЗАКРЫТАЯ ЧАСТЬ ТЕКСТА' in html
    FreeArticleRead.objects.filter(user=user).update(
        created_at=timezone.now() - timezone.timedelta(hours=25)
    )
    html = c.get(a2.url).content.decode()
    assert 'ЗАКРЫТАЯ ЧАСТЬ ТЕКСТА' not in html
    assert 'Пробный доступ использован' in html
    # даже уже прочитанная ранее статья после окна закрыта
    html = c.get(a1.url).content.decode()
    assert 'ЗАКРЫТАЯ ЧАСТЬ ТЕКСТА' not in html


@pytest.mark.django_db
def test_free_trial_disabled_locks_registered_user(site):
    from website.models import SubscriptionSettings
    cfg = SubscriptionSettings.get()
    cfg.free_trial_enabled = False
    cfg.save()
    idx = _index(site)
    article = _article(idx)
    user = User.objects.create_user('nf@example.ru', email='nf@example.ru', password='x')
    c = Client(); c.force_login(user)
    html = c.get(article.url).content.decode()
    assert 'ЗАКРЫТАЯ ЧАСТЬ ТЕКСТА' not in html
    assert 'gl-offer__card--paid' in html


@pytest.mark.django_db
def test_offer_css_and_gradient_styles_are_rendered(site, client):
    """Стили блока предложения и градиента должны реально попадать в HTML
    (блок extra_head, а не несуществующий extra_css)."""
    idx = _index(site)
    article = _article(idx)
    html = client.get(article.url).content.decode()
    assert '.gl-offer__card' in html
    assert '.gl-article-body--cut .gl-article-fade' in html
    assert 'linear-gradient' in html


@pytest.mark.django_db
def test_staff_sees_paywall_on_live_page(site, client):
    """Staff на опубликованной странице видит пейволл как читатель
    (полный текст — только в предпросмотре Wagtail)."""
    idx = _index(site)
    article = _article(idx)
    staff = User.objects.create_superuser('admin2@example.ru', email='admin2@example.ru', password='x')
    client.force_login(staff)
    html = client.get(article.url).content.decode()
    assert 'ОТКРЫТАЯ ЧАСТЬ АНОНСА' in html
    assert 'ЗАКРЫТАЯ ЧАСТЬ ТЕКСТА' not in html
    assert 'gl-offer__card--paid' in html


@pytest.mark.django_db
def test_offer_details_collapsed_by_default_and_equal_height_css(site, client):
    idx = _index(site)
    article = _article(idx)
    html = client.get(article.url).content.decode()
    assert '<details class="gl-offer__details">' in html
    assert '<details class="gl-offer__details" open' not in html
    # Карточки одинаковой высоты, кнопки — на одном уровне: subgrid-строки
    # (фолбэк для старых браузеров — flex-колонка и stretch).
    assert 'align-items: stretch' in html
    assert 'grid-template-rows: subgrid' in html
    assert 'flex-direction: column' in html
    assert html.count('gl-offer__action') >= 2


@pytest.mark.django_db
def test_offer_texts_editable_from_admin(site, client):
    from website.models import PaywallOfferSettings
    offer = PaywallOfferSettings.get()
    offer.offer_heading = 'Заголовок из админки'
    offer.free_title = 'Тест-бесплатно'
    offer.free_button = 'Тест-кнопка'
    offer.details_label = 'Тест-детали'
    offer.paid_button = 'Тест-оплатить'
    offer.save()
    idx = _index(site)
    article = _article(idx)
    html = client.get(article.url).content.decode()
    assert 'Заголовок из админки' in html
    assert 'Тест-бесплатно' in html
    assert 'Тест-кнопка' in html
    assert 'Тест-детали' in html
    assert 'Тест-оплатить' in html


@pytest.mark.django_db
def test_promo_change_clears_cached_article_page(site, settings):
    """Отмена/смена акции в админке должна сбрасывать wagtailcache, иначе
    аноним видит старую скидку на закэшированной странице статьи."""
    from django.core.cache import cache
    from website.models import SubscriptionPromoSettings
    settings.WAGTAIL_CACHE = True
    promo = SubscriptionPromoSettings.get()
    promo.discount_percent = 50
    promo.save()
    cache.clear()
    idx = _index(site)
    article = _article(idx)
    html = Client().get(article.url).content.decode()
    assert 'Скидка 50%' in html

    promo.discount_percent = None
    promo.save()
    html = Client().get(article.url).content.decode()
    assert 'Скидка 50%' not in html
    assert '2450 ₽' not in html


@pytest.mark.django_db
def test_promo_old_price_and_discount_display(site, client):
    from decimal import Decimal
    from website.models import SubscriptionPromoSettings
    promo = SubscriptionPromoSettings.get()
    idx = _index(site)
    article = _article(idx)

    # Скидка в процентах: старая цена (базовая) зачёркнута, новая крупно, надпись «Скидка N%».
    promo.discount_percent = 20
    promo.save()
    html = client.get(article.url).content.decode()
    assert '<s>4900 ₽</s>' in html
    assert '<strong>3920 ₽</strong>' in html
    assert 'Скидка 20%' in html
    assert '−20%' not in html

    # Скидка суммой: новая цена = базовая − сумма.
    promo.discount_percent = None
    promo.discount_amount = Decimal('1000.00')
    promo.save()
    html = client.get(article.url).content.decode()
    assert '<s>4900 ₽</s>' in html
    assert '<strong>3900 ₽</strong>' in html
    # При скидке суммой процент рассчитывается автоматически (1000 / 4900 ≈ 20,4%)
    assert 'Скидка 20,4%' in html
    assert 'Скидка 1000 ₽' not in html

    # Без скидки old_price — просто зачёркнутая старая цена, без надписи «Скидка».
    promo.discount_amount = None
    promo.old_price = Decimal('5900.00')
    promo.save()
    html = client.get(article.url).content.decode()
    assert '<s>5900 ₽</s>' in html
    assert '<strong>4900 ₽</strong>' in html
    assert 'Скидка 20,4%' not in html
    assert 'Скидка 20%' not in html

    # Если заполнены и процент, и сумма — приоритет у процента.
    promo.old_price = None
    promo.discount_percent = 15
    promo.discount_amount = Decimal('1000.00')
    promo.save()
    html = client.get(article.url).content.decode()
    assert '<s>4900 ₽</s>' in html
    assert '<strong>4165 ₽</strong>' in html
    assert 'Скидка 15%' in html
    assert 'Скидка 20,4%' not in html

    promo.discount_percent = None
    promo.discount_amount = None
    promo.save()
    html = client.get(article.url).content.decode()
    assert 'class="gl-offer__discount"' not in html
    assert '<s>' not in html
