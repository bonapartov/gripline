"""Отправка URL в IndexNow (Яндекс; Google протокол не использует)."""

import logging
import threading
from urllib.parse import urlparse

import requests
from django.conf import settings
from wagtail.models import Site


logger = logging.getLogger(__name__)


def _host_and_base():
    site = Site.objects.filter(is_default_site=True).first()
    if site and site.root_url:
        parsed = urlparse(site.root_url)
        return parsed.netloc, site.root_url.rstrip('/') + '/'
    base = getattr(settings, 'BASE_URL', 'https://gripline.ru').rstrip('/')
    return urlparse(base).netloc, base + '/'


def send_indexnow_urls(urls):
    """Отправить URL асинхронно. Ошибки внешнего API не ломают сохранение/публикацию."""
    try:
        from .models import SeoAdvancedSettings
        cfg = SeoAdvancedSettings.get()
    except Exception:
        return
    if not cfg.indexnow_enabled or not cfg.indexnow_key or not urls:
        return
    host, base = _host_and_base()
    abs_urls = [u if u.startswith('http') else base + u.lstrip('/') for u in urls]
    payload = {'host': host, 'key': cfg.indexnow_key, 'urlList': abs_urls}

    def _send():
        try:
            requests.post('https://yandex.com/indexnow', json=payload, timeout=5)
        except Exception:
            logger.warning('IndexNow: не удалось отправить %d URL', len(abs_urls), exc_info=True)

    threading.Thread(target=_send, daemon=True).start()
