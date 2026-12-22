"""Форма обратной связи на сайте: валидация, сохранение, письма и CSRF."""
import pytest
from django.contrib.auth.models import Permission
from django.contrib.auth.models import User
from django.core import mail
from django.core.cache import cache
from django.test import Client
from django.urls import reverse

from website.feedback import service
from website.models import Feedback
from website.models import FeedbackBotSettings
from website.models import FeedbackCategory
from website.models import FeedbackMessage
from website.models import MailSettings


VALID = {
    'category': None,
    'text': 'На странице этапа неверно указан результат пилота.',
    'contact': 'user@example.ru',
    'consent': 'on',
    'page_url': 'https://gripline.ru/stages/1/',
    'website': '',
}


@pytest.fixture(autouse=True)
def clean_cache():
    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def env(db, settings, monkeypatch):
    settings.EMAIL_BACKEND = 'django.core.mail.backends.locmem.EmailBackend'
    settings.BASE_URL = 'https://gripline.ru'
    cfg = FeedbackBotSettings.get()
    cfg.web_form_enabled = True
    cfg.max_text_length = 2000
    cfg.save()
    mail_cfg = MailSettings.get()
    mail_cfg.admin_notify_email = 'admin@example.ru'
    mail_cfg.save()
    cat = FeedbackCategory.objects.create(
        slug='data-error', title='Ошибка в данных', emoji='🐞', deep_link_code='err',
        widget_hint='Неточность на странице',
    )
    telegram_calls = []
    monkeypatch.setattr(
        'website.feedback.notify.notify_web_feedback',
        lambda obj: telegram_calls.append(obj.pk),
    )
    return cat, telegram_calls


def _post(client, cat, extra=None, **over):
    data = dict(VALID)
    data['category'] = cat.pk
    data.update(over)
    return client.post('/feedback/send/', data, **(extra or {}))


def test_csrf_endpoint_sets_cookie_and_token(env):
    client = Client(enforce_csrf_checks=True)
    resp = client.get('/feedback/csrf/')
    assert resp.status_code == 200
    data = resp.json()
    assert data['token']
    assert 'csrftoken' in resp.cookies
    assert 'no-store' in resp.headers['Cache-Control']


def test_submit_requires_csrf(env):
    cat, _ = env
    client = Client(enforce_csrf_checks=True)
    resp = _post(client, cat)
    assert resp.status_code == 403


def test_valid_submit_creates_feedback_message_and_notifies(env):
    cat, telegram_calls = env
    client = Client(enforce_csrf_checks=True)
    token = client.get('/feedback/csrf/').json()['token']
    resp = _post(client, cat, extra={'HTTP_X_CSRFTOKEN': token})
    assert resp.status_code == 200, resp.content
    data = resp.json()
    assert data['ok'] and data['auto_reply'] is True and data['number']
    fb = Feedback.objects.get(pk=data['number'])
    assert fb.channel == Feedback.CHANNEL_WEB
    assert fb.category == cat
    assert fb.contact == 'user@example.ru'
    assert fb.contact_kind == Feedback.CONTACT_EMAIL
    assert fb.page_url == 'https://gripline.ru/stages/1/'
    assert fb.user is None
    msg = fb.messages.get()
    assert msg.direction == FeedbackMessage.DIR_IN
    assert msg.text == VALID['text']
    assert telegram_calls == [fb.pk]
    # админское письмо + автоответ
    assert len(mail.outbox) == 2
    admin_mail = next(m for m in mail.outbox if m.to == ['admin@example.ru'])
    auto_mail = next(m for m in mail.outbox if m.to == ['user@example.ru'])
    assert 'Новое обращение' in admin_mail.subject
    assert 'Обращение №' in auto_mail.subject
    html = dict((t, c) for c, t in auto_mail.alternatives)['text/html']
    assert 'Обращение принято' in html
    assert 'gripline.ru' in auto_mail.body
    assert '{{' not in html + auto_mail.body and '{%' not in html + auto_mail.body


def test_submit_without_contact_sends_only_admin_mail(env):
    cat, telegram_calls = env
    resp = _post(Client(), cat, contact='')
    assert resp.status_code == 200
    data = resp.json()
    assert data['ok'] and data['auto_reply'] is False
    fb = Feedback.objects.get(pk=data['number'])
    assert fb.contact == '' and fb.contact_kind == ''
    assert [m.to for m in mail.outbox] == [['admin@example.ru']]
    assert telegram_calls == [fb.pk]


def test_contact_detection(env):
    cat, _ = env
    for value, kind in [('@pilot', Feedback.CONTACT_TELEGRAM),
                        ('https://max.ru/u/123', Feedback.CONTACT_MAX),
                        ('vk.com/gripline', Feedback.CONTACT_VK),
                        ('+7 999 123-45-67', Feedback.CONTACT_OTHER)]:
        resp = _post(Client(), cat, contact=value)
        assert resp.status_code == 200
        fb = Feedback.objects.get(pk=resp.json()['number'])
        assert fb.contact == value and fb.contact_kind == kind


def test_invalid_fields_rejected(env):
    cat, _ = env
    resp = _post(Client(), cat, text='коротко', consent='')
    assert resp.status_code == 400
    data = resp.json()
    assert data['ok'] is False
    assert 'text' in data['errors'] and 'consent' in data['errors']
    assert Feedback.objects.count() == 0 and mail.outbox == []


def test_honeypot_silently_accepted_without_save(env):
    cat, telegram_calls = env
    resp = _post(Client(), cat, website='http://spam.example')
    assert resp.status_code == 200 and resp.json()['ok'] is True
    assert Feedback.objects.count() == 0
    assert mail.outbox == [] and telegram_calls == []


def test_rate_limit_after_configured_submissions(env):
    cat, _ = env
    cfg = FeedbackBotSettings.get()
    cfg.web_rate_limit_per_hour = 2
    cfg.save()
    client = Client()
    for _ in range(2):
        assert _post(client, cat, contact='').status_code == 200
    resp = _post(client, cat, contact='')
    assert resp.status_code == 429 and resp.json()['ok'] is False
    assert Feedback.objects.count() == 2


def test_unsafe_page_url_is_dropped(env):
    cat, _ = env
    resp = _post(Client(), cat, contact='', page_url='javascript:alert(1)')
    assert resp.status_code == 200
    assert Feedback.objects.get(pk=resp.json()['number']).page_url == ''


def test_source_context_saved(env):
    cat, _ = env
    resp = _post(Client(), cat, contact='', source_kind='pilot', source_id='42')
    assert resp.status_code == 200
    fb = Feedback.objects.get(pk=resp.json()['number'])
    assert (fb.source_kind, fb.source_id) == ('pilot', 42)


def test_anonymize_clears_web_contact_fields(env):
    cat, _ = env
    resp = _post(Client(), cat)
    fb = Feedback.objects.get(pk=resp.json()['number'])
    service.anonymize_feedback(fb)
    fb.refresh_from_db()
    assert fb.contact == '' and fb.contact_kind == '' and fb.page_url == ''
    assert fb.channel == Feedback.CHANNEL_WEB and fb.anonymized_at
    assert fb.messages.count() == 0


def test_widget_shows_web_form_and_channel_links(env):
    from django.template import Context
    from django.template import Template
    cat, _ = env
    cfg = FeedbackBotSettings.get()
    cfg.max_url = 'https://max.ru/join/test'
    cfg.vk_url = 'https://vk.com/gripline'
    cfg.privacy_policy_url = 'https://gripline.ru/legal/privacy-custom/'
    cfg.web_text_min_length = 12
    cfg.save()
    cache.delete('feedback_widget_config_v3')
    html = Template('{% load feedback_tags %}{% feedback_widget %}').render(Context({}))
    assert 'data-fb-open-form' in html
    assert 'Написать на сайте' in html
    assert 'Ошибка в данных' in html
    assert 'https://max.ru/join/test' in html
    assert 'https://vk.com/gripline' in html
    assert 'mailto:admin@example.ru' in html
    assert 'https://gripline.ru/legal/privacy-custom/' in html
    assert 'minlength="12"' in html
    assert 'csrfmiddlewaretoken' in html
    # CSRF-токен не зашивается в кэшируемый HTML страницы
    assert 'value=""' in html.split('csrfmiddlewaretoken')[1][:40]


def test_admin_inspect_shows_channel_contact_and_page(env):
    cat, _ = env
    from django.contrib.auth.models import User
    resp = _post(Client(), cat)
    fb = Feedback.objects.get(pk=resp.json()['number'])
    client = Client()
    client.force_login(User.objects.create_superuser('root2', 'root2@example.ru', 'pw'))
    page = client.get(f'/admin/website/feedback/inspect/{fb.pk}/')
    assert page.status_code == 200
    html = page.content.decode()
    assert 'Форма на сайте' in html
    assert 'user@example.ru' in html
    assert 'https://gripline.ru/stages/1/' in html


def test_notify_web_feedback_text_has_admin_link_without_pii(env):
    cat, _ = env
    from website.feedback import notify
    resp = _post(Client(), cat)
    fb = Feedback.objects.get(pk=resp.json()['number'])
    text = notify.web_feedback_text(fb)
    assert f'№{fb.pk}' in text
    assert 'feedback/inspect' in text or 'feedback' in text
    assert 'user@example.ru' not in text
    assert VALID['text'] not in text


def test_privacy_policy_mentions_web_feedback_form():
    from pathlib import Path
    html = (Path(__file__).resolve().parents[1] / 'legal_pages' / 'privacy.html').read_text()
    assert 'форму обратной связи на Сайте' in html
    assert '4.6.2.' in html
    assert 'формы обратной связи на Сайте' in html


def test_auto_reply_can_be_disabled_in_settings(env):
    cat, _ = env
    cfg = FeedbackBotSettings.get()
    cfg.web_auto_reply_enabled = False
    cfg.save()
    resp = _post(Client(), cat)
    assert resp.status_code == 200
    data = resp.json()
    assert data['ok'] and data['auto_reply'] is False
    assert [m.to for m in mail.outbox] == [['admin@example.ru']]


def test_min_text_length_comes_from_settings(env):
    cat, _ = env
    cfg = FeedbackBotSettings.get()
    cfg.web_text_min_length = 30
    cfg.save()
    resp = _post(Client(), cat, text='Короткое сообщение.')
    assert resp.status_code == 400
    assert 'text' in resp.json()['errors']


def _admin_feedback(env, contact='user@example.ru'):
    cat, _ = env
    resp = _post(Client(), cat, contact=contact)
    assert resp.status_code == 200
    return Feedback.objects.get(pk=resp.json()['number'])


def _admin_client(username='admin_reply'):
    admin = User.objects.create_superuser(username, f'{username}@example.ru', 'pw')
    client = Client()
    client.force_login(admin)
    return admin, client


def test_admin_reply_sends_email_and_records_message(env):
    fb = _admin_feedback(env)
    mail.outbox.clear()
    admin, client = _admin_client()
    inspect_url = f'/admin/website/feedback/inspect/{fb.pk}/'
    html = client.get(inspect_url).content.decode()
    assert 'Ответить на e-mail' in html and 'user@example.ru' in html
    resp = client.post(reverse('feedback_reply', args=[fb.pk]), {'reply_text': 'Проверили, исправили.'})
    assert resp.status_code == 302
    msg = fb.messages.get(direction=FeedbackMessage.DIR_OUT)
    assert msg.text == 'Проверили, исправили.'
    assert msg.delivered is True and msg.created_by_id == admin.pk
    fb.refresh_from_db()
    assert fb.status == Feedback.STATUS_IN_WORK
    assert len(mail.outbox) == 1
    reply = mail.outbox[0]
    assert reply.to == ['user@example.ru']
    assert 'Ответ на обращение' in reply.subject
    html_body = dict((t, ct) for ct, t in reply.alternatives)['text/html']
    assert 'Проверили, исправили.' in html_body
    assert '{{' not in html_body + reply.body and '{%' not in html_body + reply.body
    page = client.get(inspect_url).content.decode()
    assert 'Проверили, исправили.' in page and str(admin) in page


def test_admin_reply_only_for_email_contact(env):
    fb = _admin_feedback(env, contact='@pilot')
    _, client = _admin_client()
    inspect_url = f'/admin/website/feedback/inspect/{fb.pk}/'
    html = client.get(inspect_url).content.decode()
    assert 'Ответить на e-mail' not in html
    assert 'ответьте вручную' in html
    resp = client.post(reverse('feedback_reply', args=[fb.pk]), {'reply_text': 'Ответ'})
    assert resp.status_code == 302
    assert not fb.messages.filter(direction=FeedbackMessage.DIR_OUT).exists()


def test_admin_reply_requires_change_permission(env):
    fb = _admin_feedback(env)
    user = User.objects.create_user('mod_reply', password='pw')
    user.user_permissions.add(
        Permission.objects.get(codename='access_admin'),
        Permission.objects.get(codename='view_feedback'),
    )
    client = Client()
    client.force_login(user)
    resp = client.post(reverse('feedback_reply', args=[fb.pk]), {'reply_text': 'Ответ'})
    assert resp.status_code == 403
    assert not fb.messages.filter(direction=FeedbackMessage.DIR_OUT).exists()


def test_admin_reply_handles_mail_failure(env, monkeypatch):
    fb = _admin_feedback(env)
    mail.outbox.clear()
    _, client = _admin_client()

    def boom(*args, **kwargs):
        raise RuntimeError('smtp down')
    monkeypatch.setattr('website.feedback.replies.send_templated_mail', boom)
    resp = client.post(reverse('feedback_reply', args=[fb.pk]), {'reply_text': 'Ответ после сбоя'})
    assert resp.status_code == 302
    msg = fb.messages.get(direction=FeedbackMessage.DIR_OUT)
    assert msg.delivered is False and msg.text == 'Ответ после сбоя'
    assert mail.outbox == []
    page = client.get(f'/admin/website/feedback/inspect/{fb.pk}/').content.decode()
    assert 'не доставлено' in page
