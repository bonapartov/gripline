"""Ротация паролей существующих демо-аккаунтов.

Пароль берётся из GRIPLINE_DEMO_PASSWORD или генерируется случайным (как в setup_demo_accounts).
Демо-слоты входят через demo_login без пароля, поэтому случайный пароль не мешает демо-доступу.
"""
from django.core.management.base import BaseCommand

from demo.management.commands.setup_demo_accounts import rotate_demo_passwords


class Command(BaseCommand):
    help = 'Сменить пароли существующих демо-аккаунтов (env GRIPLINE_DEMO_PASSWORD или случайный)'

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true', help='Только показать число аккаунтов')

    def handle(self, *args, dry_run=False, **options):
        count = rotate_demo_passwords(dry_run=dry_run)
        if dry_run:
            self.stdout.write(f'Будет обновлено демо-аккаунтов: {count}')
        else:
            self.stdout.write(self.style.SUCCESS(f'Пароли демо-аккаунтов обновлены: {count}'))
