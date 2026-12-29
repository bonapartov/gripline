"""Попытка автопродления подписок с включённым auto_renew.

Запуск (крон, раз в день):
    python manage.py subscription_renewals --dry-run
    python manage.py subscription_renewals

Пока платёжный провайдер не выбран, работает ручной режим (manual) —
рекуррентных списаний нет, команда ничего не списывает. После подключения
провайдера (ЮKassa / CloudPayments / Т-Банк) здесь начнут проходить
списания через PaymentProvider.charge_subscription().
"""

from django.core.management.base import BaseCommand

from website.services.payments import get_provider
from website.services.payments import process_due_renewals


class Command(BaseCommand):
    help = 'Продлевает подписки с автопродлением (рекуррентное списание)'

    def add_arguments(self, parser):
        parser.add_argument(
            '--dry-run',
            action='store_true',
            help='Показать, что будет обработано, без списаний',
        )

    def handle(self, *args, **options):
        provider = get_provider()
        if not getattr(provider, 'supports_recurring', False):
            self.stdout.write(self.style.WARNING(
                'Платежный провайдер с автоплатежами не подключён (режим '
                f'«{provider.code}») — автопродление не выполняется.'
            ))
            return

        processed = process_due_renewals(dry_run=options['dry_run'])
        verb = 'обработано (dry-run)' if options['dry_run'] else 'обработано'
        self.stdout.write(self.style.SUCCESS(
            f'Готово. {verb}: {len(processed)}.'
        ))
