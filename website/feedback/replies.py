"""Ответ администратора по обращению из Wagtail-админки.

Автоматически отправить письмо можно только на e-mail (контакт вида
Feedback.CONTACT_EMAIL). Для Telegram/MAX/VK-ников админка показывает
контакт для ручного ответа: Bot API не умеет писать по username.
"""
import logging

from django.core.exceptions import ValidationError

from website.mail import send_templated_mail
from website.models import Feedback
from website.models import FeedbackBotSettings
from website.models import FeedbackMessage


logger = logging.getLogger('feedback')


def can_email_reply(feedback):
    return feedback.contact_kind == Feedback.CONTACT_EMAIL and bool(feedback.contact)


def reply_to_feedback(feedback, text, user):
    text = (text or '').strip()
    cfg = FeedbackBotSettings.get()
    if not text:
        raise ValidationError('Введите текст ответа.')
    if len(text) > cfg.max_text_length:
        raise ValidationError(f'Ответ слишком длинный (максимум {cfg.max_text_length} символов).')
    if not can_email_reply(feedback):
        raise ValidationError('Автоматическая отправка ответа доступна только для контакта e-mail.')

    subject = f'Ответ на обращение №{feedback.pk} — Gripline'
    category = str(feedback.category) if feedback.category else '—'
    rows = [
        ('Номер обращения', f'№{feedback.pk}'),
        ('Тема', category),
    ]
    context = {
        'subject': subject,
        'preheader': f'Ответ по обращению №{feedback.pk}.',
        'title': f'Ответ по обращению №{feedback.pk}',
        'number': feedback.pk,
        'reply': text,
        'rows': rows,
    }
    delivered = False
    try:
        sent = send_templated_mail('feedback_reply', subject, [feedback.contact], context, fail_silently=False)
        delivered = bool(sent)
    except Exception:
        logger.exception('Не удалось отправить ответ администратора по обращению №%s', feedback.pk)

    msg = FeedbackMessage.objects.create(
        feedback=feedback,
        direction=FeedbackMessage.DIR_OUT,
        text=text,
        delivered=delivered,
        created_by=user,
    )
    if feedback.status == Feedback.STATUS_NEW:
        feedback.status = Feedback.STATUS_IN_WORK
        feedback.save(update_fields=['status', 'updated_at'])
    return msg
