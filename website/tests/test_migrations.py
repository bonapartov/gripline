import os
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

import pytest
from django.conf import settings
from django.core.management import call_command


@pytest.mark.django_db
def test_makemigrations_check():
    call_command('makemigrations', '--check', '--dry-run', verbosity=0)


@pytest.mark.skipif(not os.environ.get('CI'), reason='Создаёт временную БД; запускается в CI')
def test_migrations_replay_on_clean_database():
    import psycopg

    db = settings.DATABASES['default']
    host = db.get('HOST') or os.environ.get('POSTGRES_HOST') or 'localhost'
    port = db.get('PORT') or os.environ.get('POSTGRES_PORT') or '5432'
    user = db.get('USER') or os.environ.get('POSTGRES_USER')
    password = db.get('PASSWORD') or os.environ.get('POSTGRES_PASSWORD')
    temp_db = f'gripline_migration_check_{uuid.uuid4().hex[:10]}'
    admin_params = {
        'host': host,
        'port': port,
        'user': user,
        'password': password,
        'dbname': 'postgres',
    }

    with psycopg.connect(**admin_params, autocommit=True) as conn:
        conn.execute(f'CREATE DATABASE "{temp_db}"')
    try:
        with tempfile.TemporaryDirectory() as tmp:
            settings_file = Path(tmp) / 'migration_check_settings.py'
            settings_file.write_text(
                "from mysite.settings.base import *\n"
                "DEBUG = True\n"
                "SECRET_KEY = 'migration-replay-check'\n"
                "ALLOWED_HOSTS = ['*']\n"
                "WAGTAIL_CACHE = False\n",
                encoding='utf-8',
            )
            env = os.environ.copy()
            env['DJANGO_SETTINGS_MODULE'] = 'migration_check_settings'
            pythonpath = [tmp, str(settings.BASE_DIR)]
            if env.get('PYTHONPATH'):
                pythonpath.append(env['PYTHONPATH'])
            env['PYTHONPATH'] = os.pathsep.join(pythonpath)
            env.update({
                'POSTGRES_DB': temp_db,
                'POSTGRES_USER': str(user or ''),
                'POSTGRES_PASSWORD': str(password or ''),
                'POSTGRES_HOST': str(host),
                'POSTGRES_PORT': str(port),
            })
            result = subprocess.run(
                [sys.executable, 'manage.py', 'migrate', '--noinput', '--settings=migration_check_settings'],
                cwd=str(settings.BASE_DIR),
                env=env,
                capture_output=True,
                text=True,
                timeout=300,
            )
            assert result.returncode == 0, (result.stdout + result.stderr)[-4000:]
    finally:
        with psycopg.connect(**admin_params, autocommit=True) as conn:
            conn.execute(f'DROP DATABASE IF EXISTS "{temp_db}" WITH (FORCE)')
