"""Контроль актуальности материализованных кэшей аналитики.

При изменении RaceResult сигнал ставит отметку `caches_dirty_at`.
Каждая команда пересчёта обновляет собственную метку времени; кэш считается
устаревшим, если его метка отсутствует или старше отметки об изменении данных.
"""
from django.utils import timezone


DIRTY_KEY = 'caches_dirty_at'
CACHES = (
    ('ratings', 'Рейтинги', 'last_updated'),
    ('standings', 'Турнирные таблицы', 'standings_updated_at'),
    ('records', 'Рекорды трасс', 'records_updated_at'),
    ('pulse', 'Пульс', 'pulse_updated_at'),
)


def _set_meta(key, moment=None):
    from website.models import AnalyticsMetadata
    obj, _ = AnalyticsMetadata.objects.update_or_create(
        key=key,
        defaults={'value': moment or timezone.now()},
    )
    return obj


def mark_caches_dirty(moment=None):
    return _set_meta(DIRTY_KEY, moment)


def mark_cache_updated(key, moment=None):
    return _set_meta(key, moment)


def cache_status():
    from website.models import AnalyticsMetadata

    keys = [DIRTY_KEY] + [meta_key for _, _, meta_key in CACHES]
    values = dict(AnalyticsMetadata.objects.filter(key__in=keys).values_list('key', 'value'))
    dirty = values.get(DIRTY_KEY)
    status = []
    for key, label, meta_key in CACHES:
        updated = values.get(meta_key)
        stale = bool(dirty and (updated is None or updated < dirty))
        status.append({
            'key': key,
            'label': label,
            'updated_at': updated,
            'stale': stale,
        })
    return status


def stale_caches():
    return [item for item in cache_status() if item['stale']]
