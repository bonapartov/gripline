"""Напоминания о продлении подписки.

Запуск (крон, например раз в день):
    python manage.py subscription_reminders --dry-run   # показать, кому уйдёт
    python manage.py subscription_reminders             # разослать

Правило: подписке осталось <= reminder_days_before дней (из настроек
«Подписка → Настройки»), и за этот период ещё не было напоминания —
отправляем письмо и пишем в журнал уведомлений. Повторная команда в тот же
день ничего не продублирует.
"""

from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone

from website.models import Subscription
from website.models import SubscriptionNotification
from website.models import SubscriptionSettings
from website.services.subscription_notifications import send_renewal_reminder


class Command(BaseCommand):
    help = 'Рассылает напоминания о продлении подписки перед окончанием срока'

    def add_arguments(self, parser):
        parser.add_argument(
            '--dry-run',
            action='store_true',
            help='Только показать получателей, письма не отправлять',
        )

    def handle(self, *args, **options):
        dry_run = options['dry_run']
        cfg = SubscriptionSettings.get()
        days = cfg.reminder_days_before
        now = timezone.now()
        threshold = now + timedelta(days=days)

        candidates = Subscription.objects.filter(
            paid_until__gt=now, paid_until__lte=threshold
        ).select_related('user')

        sent = skipped = 0
        for sub in candidates:
            already = SubscriptionNotification.objects.filter(
                subscription=sub,
                kind='reminder',
                created_at__gte=now - timedelta(days=max(days, 1)),
            ).exists()
            if already:
                skipped += 1
                continue
            if dry_run:
                self.stdout.write(
                    f'  {sub.user.email} — до {sub.paid_until:%d.%m.%Y} '
                    f'(осталось {sub.days_left} дн.)'
                )
            else:
                record = send_renewal_reminder(sub)
                status = record.get_status_display() if record else '—'
                self.stdout.write(
                    f'  {sub.user.email} — письмо: {status}'
                )
            sent += 1

        label = 'будет отправлено' if dry_run else 'отправлено'
        self.stdout.write(self.style.SUCCESS(
            f'Готово. {label}: {sent}, пропущено (уже напоминали): {skipped}.'
        ))
