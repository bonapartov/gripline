# -*- coding: utf-8 -*-
"""
Добивает погоду для групп результатов (RaceClassResultGroup), у которых
она пустая. Запуск: python manage.py backfill_weather

Погода не запрашивается в сигнале сохранения группы: архивный API Open-Meteo
на дату этапа обычно доступен только после гонки, а страницы этапов создаются
заранее. Эта команда добивает поля пакетом и по расписанию (имеет смысл гонять
её периодически, например раз в неделю через cron).
"""

from django.core.management.base import BaseCommand

from website.dashboard.jobs import record_job
from website.models import RaceClassResultGroup
from website.weather_utils import fetch_weather_data


class Command(BaseCommand):
    help = 'Добивает погоду для групп результатов, у которых она ещё не заполнена'

    def handle(self, *args, **options):
        with record_job('backfill_weather') as info:
            groups = RaceClassResultGroup.objects.filter(air_temperature__isnull=True).select_related('page__track')

            updated = 0
            skipped_no_track = 0
            skipped_no_occurrence = 0
            failed = 0

            for group in groups:
                page = group.page
                track = page.track if page else None
                if not track or track.latitude is None or track.longitude is None:
                    skipped_no_track += 1
                    continue

                occurrence = page.occurrences.first()
                if not occurrence:
                    skipped_no_occurrence += 1
                    continue

                weather_data = fetch_weather_data(
                    latitude=track.latitude,
                    longitude=track.longitude,
                    target_date=occurrence.end,
                    target_time=group.race_time,
                )

                if not weather_data:
                    failed += 1
                    continue

                RaceClassResultGroup.objects.filter(pk=group.pk).update(**weather_data)
                updated += 1
                self.stdout.write(f'  Группа {group.pk} ({page.title if page else "?"}): погода обновлена')

            info['message'] = f'обновлено: {updated}, не получено: {failed}'
            self.stdout.write(self.style.SUCCESS(
                f'Готово. Обновлено: {updated}. '
                f'Без трассы/координат: {skipped_no_track}. '
                f'Без даты этапа: {skipped_no_occurrence}. '
                f'Данных в API ещё нет (дата слишком свежая/будущая): {failed}.'
            ))
