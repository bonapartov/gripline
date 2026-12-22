"""Форма обратной связи на сайте: валидация, сохранение, автоответ и уведомления."""
import logging
from urllib.parse import urlsplit

from django import forms
from django.conf import settings
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import transaction
from django.urls import NoReverseMatch
from django.urls import reverse

from website.mail import admin_notify_email
from website.mail import send_templated_mail
from website.models import Feedback
from website.models import FeedbackBotSettings
from website.models import FeedbackCategory
from website.models import FeedbackMessage

from . import notify


logger = logging.getLogger('feedback')

RATE_WINDOW_SECONDS = 3600


def _rate_key(ip):
    return f'feedback:web_rl:{ip}'


def rate_limit_allows(ip):
    limit = max(1, FeedbackBotSettings.get().web_rate_limit_per_hour or 1)
    return (cache.get(_rate_key(ip)) or 0) < limit


def consume_rate_limit(ip):
    key = _rate_key(ip)
    try:
        cache.incr(key)
    except ValueError:
        cache.set(key, 1, RATE_WINDOW_SECONDS)


def _detect_contact_kind(value):
    try:
        validate_email(value)
        return Feedback.CONTACT_EMAIL
    except ValidationError:
        pass
    low = value.lower()
    if low.startswith(('@', 't.me/')) or 't.me/' in low:
        return Feedback.CONTACT_TELEGRAM
    if 'max.ru/' in low or low.startswith('max:'):
        return Feedback.CONTACT_MAX
    if 'vk.com/' in low or low.startswith('vk:'):
        return Feedback.CONTACT_VK
    return Feedback.CONTACT_OTHER


def _clean_page_url(value):
    value = (value or '').strip()[:500]
    if value.startswith('/') and not value.startswith('//'):
        return value
    parsed = urlsplit(value)
    if parsed.scheme in ('http', 'https') and parsed.hostname in ('gripline.ru', 'www.gripline.ru'):
        return value
    return ''


class WebFeedbackForm(forms.Form):
    category = forms.ModelChoiceField(
        queryset=FeedbackCategory.objects.none(),
        error_messages={
            'required': 'Выберите тему обращения.',
            'invalid_choice': 'Выберите тему из списка.',
        },
    )
    text = forms.CharField(
        widget=forms.Textarea,
        error_messages={'required': 'Опишите вопрос.'},
    )
    contact = forms.CharField(max_length=255, required=False)
    consent = forms.BooleanField(
        required=True,
        error_messages={'required': 'Нужно согласие на обработку персональных данных.'},
    )
    # Honeypot: настоящий человек поле не видит и не заполняет.
    website = forms.CharField(required=False)
    page_url = forms.CharField(max_length=500, required=False)
    source_kind = forms.CharField(max_length=10, required=False)
    source_id = forms.IntegerField(min_value=1, required=False)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        cfg = FeedbackBotSettings.get()
        self.max_text_length = cfg.max_text_length
        self.min_text_length = cfg.web_text_min_length
        self.fields['text'].max_length = self.max_text_length
        self.fields['text'].widget.attrs['maxlength'] = self.max_text_length
        self.fields['text'].widget.attrs['minlength'] = self.min_text_length
        self.fields['category'].queryset = FeedbackCategory.objects.filter(is_active=True).order_by('sort_order', 'id')
        self.contact_kind = ''

    def clean_text(self):
        value = self.cleaned_data['text'].strip()
        if len(value) < self.min_text_length:
            raise ValidationError(f'Опишите вопрос подробнее (не менее {self.min_text_length} символов).')
        if len(value) > self.max_text_length:
            raise ValidationError(f'Сообщение слишком длинное (максимум {self.max_text_length} символов).')
        return value

    def clean_contact(self):
        value = (self.cleaned_data['contact'] or '').strip()
        self.contact_kind = _detect_contact_kind(value) if value else ''
        return value

    def clean_page_url(self):
        return _clean_page_url(self.cleaned_data.get('page_url'))

    def clean_source_kind(self):
        value = self.cleaned_data.get('source_kind') or ''
        return value if value in dict(Feedback.SOURCE_CHOICES) else ''

    def clean(self):
        cleaned = super().clean()
        if cleaned.get('source_kind') and not cleaned.get('source_id'):
            cleaned['source_kind'] = ''
        if cleaned.get('source_id') and not cleaned.get('source_kind'):
            cleaned['source_id'] = None
        return cleaned


def create_web_feedback(form):
    cleaned = form.cleaned_data
    with transaction.atomic():
        fb = Feedback.objects.create(
            channel=Feedback.CHANNEL_WEB,
            category=cleaned['category'],
            contact=cleaned.get('contact') or '',
            contact_kind=getattr(form, 'contact_kind', ''),
            page_url=cleaned.get('page_url') or '',
            source_kind=cleaned.get('source_kind') or '',
            source_id=cleaned.get('source_id'),
        )
        FeedbackMessage.objects.create(
            feedback=fb,
            direction=FeedbackMessage.DIR_IN,
            text=cleaned['text'],
        )
    return fb


def _feedback_text(feedback):
    return feedback.messages.filter(direction=FeedbackMessage.DIR_IN).values_list('text', flat=True).first() or ''


def _admin_url(feedback):
    base = settings.BASE_URL.rstrip('/')
    try:
        return base + reverse('website_feedback_modeladmin_inspect', args=[feedback.pk])
    except NoReverseMatch:
        return f'{base}/admin/website/feedback/inspect/{feedback.pk}/'


def notify_admins(feedback):
    notify.notify_web_feedback(feedback)
    preview = _feedback_text(feedback)
    subject = f'[Gripline] Новое обращение №{feedback.pk} с сайта'
    category = str(feedback.category) if feedback.category else '—'
    rows = [
        ('Номер', f'№{feedback.pk}'),
        ('Категория', category),
        ('Контакт для ответа', feedback.contact),
        ('Страница', feedback.page_url),
        ('Текст обращения', preview),
    ]
    context = {
        'admin': True,
        'subject': subject,
        'preheader': f'Новое обращение №{feedback.pk}: {category}.',
        'title': f'Обращение №{feedback.pk}',
        'rows': [(label, value) for label, value in rows if value],
        'admin_url': _admin_url(feedback),
    }
    try:
        send_templated_mail('admin_feedback', subject, [admin_notify_email()], context, fail_silently=True)
    except Exception:
        logger.exception('Не удалось отправить письмо администратору об обращении №%s', feedback.pk)


def send_auto_reply(feedback):
    if not FeedbackBotSettings.get().web_auto_reply_enabled:
        return False
    if feedback.contact_kind != Feedback.CONTACT_EMAIL or not feedback.contact:
        return False
    preview = _feedback_text(feedback)
    subject = f'Обращение №{feedback.pk} принято — Gripline'
    category = str(feedback.category) if feedback.category else '—'
    rows = [
        ('Номер обращения', f'№{feedback.pk}'),
        ('Тема', category),
        ('Текст обращения', preview),
    ]
    context = {
        'subject': subject,
        'preheader': 'Ваше обращение принято. Мы ответим на указанный адрес.',
        'title': f'Обращение №{feedback.pk} принято',
        'number': feedback.pk,
        'rows': rows,
    }
    try:
        sent = send_templated_mail('feedback_received', subject, [feedback.contact], context, fail_silently=False)
    except Exception:
        logger.exception('Не удалось отправить автоответ по обращению №%s', feedback.pk)
        return False
    return bool(sent)
