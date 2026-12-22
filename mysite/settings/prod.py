import os

from dotenv import load_dotenv

from .base import *


load_dotenv()

# SECURITY WARNING: don't run with debug turned on in production!
DEBUG = os.getenv('DEBUG', 'False') == 'True'

# SECURITY WARNING: keep the secret key used in production secret!
SECRET_KEY = os.getenv('SECRET_KEY')

# Add your site's domain name(s) here.
# cleantogo.ru убран 02.11.2026: домен указывает на этот же сервер, но к сайту
# отношения не имеет, и Google проиндексировал страницы под ним. Чужой Host
# теперь отсекается catch-all 301 в nginx (deploy/nginx/catchall.conf), а
# запрос, дошедший до Django мимо него, получает 400.
ALLOWED_HOSTS = ['gripline.ru', 'www.gripline.ru']

# Базовый URL сайта для ссылок в письмах (base.py содержит localhost-адрес для локальной разработки)
BASE_URL = 'https://gripline.ru'

# PostgreSQL Database (overrides base.py)
DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.postgresql',
        'NAME': os.getenv('POSTGRES_DB'),
        'USER': os.getenv('POSTGRES_USER'),
        'PASSWORD': os.getenv('POSTGRES_PASSWORD'),
        'HOST': os.getenv('POSTGRES_HOST', 'localhost'),
        'PORT': os.getenv('POSTGRES_PORT', '5432'),
        'OPTIONS': {
          'client_encoding': 'UTF8',
        },
    }
}

# Enable timezone support
USE_TZ = True
TIME_ZONE = 'Europe/Moscow'

# Email settings
DEFAULT_FROM_EMAIL = 'Gripline <gripline.ru@yandex.ru>'
# admin@gripline.ru ничего не принимает (на MX-сервере нет почтовика). Письма
# о сбоях шлёт website.log.ThrottledAdminEmailHandler на адрес из админки,
# ADMINS оставлен для прочего кода Django, который читает его напрямую.
ADMINS = [("Gripline", "gripline.ru@yandex.ru")]
MANAGERS = ADMINS
SERVER_EMAIL = DEFAULT_FROM_EMAIL

# Cache
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.filebased.FileBasedCache",
        "LOCATION": BASE_DIR / "cache",
        "KEY_PREFIX": "coderedcms",
        "TIMEOUT": 14400,
    }
}

# Static and media
STATIC_ROOT = BASE_DIR / "static"
MEDIA_ROOT = BASE_DIR / "media"

# Хешированные имена файлов (style.a1b2c3d4.css) — при каждом collectstatic
# меняется имя изменённого файла, значит меняется и URL в {% static %}.
# 30-дневный Cache-Control на /static/ (nginx) перестаёт быть риском отдать
# протухший JS/CSS: старый URL с прежним хешем просто больше никем не
# запрашивается после деплоя.
STORAGES = {
    "default": {
        "BACKEND": "django.core.files.storage.FileSystemStorage",
    },
    "staticfiles": {
        "BACKEND": "django.contrib.staticfiles.storage.ManifestStaticFilesStorage",
    },
}

DATA_UPLOAD_MAX_MEMORY_SIZE = 20 * 1024 * 1024
FILE_UPLOAD_MAX_MEMORY_SIZE = 20 * 1024 * 1024

# Email SMTP settings — fallback-значения для website.mail.DBConfiguredEmailBackend,
# используются только пока соответствующее поле в MailSettings (Wagtail admin →
# Интеграции → Почта) пустое. host/port/tls/ssl/timeout DB-авторитетны всегда
# (см. website/models.py::MailSettings) — значения ниже дублируют их только
# как дефолт для первой строки singleton-таблицы.
EMAIL_HOST = 'smtp.yandex.ru'
EMAIL_PORT = 587
EMAIL_USE_TLS = True
EMAIL_USE_SSL = False
EMAIL_HOST_USER = os.getenv('EMAIL_HOST_USER', 'gripline.ru@yandex.ru')
EMAIL_HOST_PASSWORD = os.getenv('EMAIL_HOST_PASSWORD')
PASSWORD_RESET_TIMEOUT = 1800  # токен сброса пароля живёт 30 минут

# Security-настройки (найдено manage.py check --deploy при security-аудите,
# коммит 16d0b90). nginx уже терминирует TLS и редиректит весь HTTP на
# HTTPS (сервер-блок "managed by Certbot"), но Django этого не знает без
# SECURE_PROXY_SSL_HEADER — сам факт, что запрос до Django дошёл через
# proxy_pass по обычному HTTP, иначе читался бы как "небезопасный", и
# SECURE_SSL_REDIRECT=True зациклил бы редиректы (Django редиректит на
# https → nginx снова проксирует на Django по http → Django снова
# редиректит...). Оба параметра — только вместе, никогда по одному.
SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
SECURE_SSL_REDIRECT = True
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True

# HSTS — начинали с часа (20.09.2026): опрометчиво выставленный срок необратим
# (браузер откажется ходить по HTTP весь срок). После трёх недель стабильного
# HTTPS (11.10.2026) — стандартный год. Поддомены (INCLUDE_SUBDOMAINS) и preload
# не включены: не все поддомены проверены на HTTPS.
SECURE_HSTS_SECONDS = 31536000

# OAuth-коллбэки (Yandex/VK ID) строятся по HTTPS — в base.py оставлен False
# для локальной разработки. Код авторизации по открытому HTTP не ходит.
SOCIAL_AUTH_REDIRECT_IS_HTTPS = True

# Ссылки в письмах из Wagtail-админки (сброс пароля, уведомления модерации) —
# иначе Wagtail подставляет localhost из base.py.
WAGTAILADMIN_BASE_URL = 'https://gripline.ru'