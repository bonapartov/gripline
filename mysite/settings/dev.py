import os
from pathlib import Path

from django.core.management.utils import get_random_secret_key
from dotenv import load_dotenv


load_dotenv(Path(__file__).resolve().parent.parent.parent / ".env")

from .base import *


# SECURITY WARNING: don't run with debug turned on in production!
DEBUG = True

# Для dev/test: ключ из окружения или случайный на процесс (не хранится в репозитории).
SECRET_KEY = os.environ.get('SECRET_KEY') or get_random_secret_key()

ALLOWED_HOSTS = ["*"]

WAGTAIL_CACHE = False

# Добавляем приложения

try:
    from .local import *
except ImportError:
    pass
