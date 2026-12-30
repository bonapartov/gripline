"""Новостная рассылка: подписанные ссылки отписки для писем.

Ссылка отписки не требует входа на сайт — токен подписан Django signing
и содержит только id пользователя (персональные данные в URL не попадают).
Сама отписка происходит по POST на странице подтверждения (GET только
показывает кнопку), чтобы почтовые сканеры не отписывали человека случайно.
"""

from django.conf import settings
from django.core import signing
from django.urls import reverse


UNSUBSCRIBE_SALT = "gripline-newsletter-unsubscribe"


def make_unsubscribe_token(user):
    return signing.dumps({"user_id": user.pk}, salt=UNSUBSCRIBE_SALT)


def user_from_unsubscribe_token(token):
    try:
        payload = signing.loads(token, salt=UNSUBSCRIBE_SALT)
        user_id = payload.get("user_id")
    except (signing.BadSignature, signing.SignatureExpired, AttributeError, TypeError):
        return None
    if not user_id:
        return None
    from django.contrib.auth.models import User

    return User.objects.filter(pk=user_id, is_active=True).first()


def unsubscribe_url(user):
    """Абсолютный URL страницы подтверждения отписки для писем."""
    if not getattr(user, "pk", None):
        return ""
    token = make_unsubscribe_token(user)
    path = reverse("newsletter_unsubscribe", kwargs={"token": token})
    base = (getattr(settings, "BASE_URL", "") or "").rstrip("/")
    return f"{base}{path}"
