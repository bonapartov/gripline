from datetime import timedelta

import pytest
from django.utils import timezone

from website.dashboard import data
from website.dashboard import health
from website.models import AnalyticsMetadata
from website.models import RaceResult
from website.services import analytics_caches
from website.signals import mark_analytics_caches_dirty


pytestmark = pytest.mark.django_db


def _mark_all_updated(moment):
    for _, _, meta_key in analytics_caches.CACHES:
        analytics_caches.mark_cache_updated(meta_key, moment)


def test_stale_caches_appear_after_results_change_and_clear_per_cache():
    now = timezone.now()
    _mark_all_updated(now - timedelta(hours=2))
    assert analytics_caches.stale_caches() == []

    analytics_caches.mark_caches_dirty(now)
    assert {item['key'] for item in analytics_caches.stale_caches()} == {
        'ratings', 'standings', 'records', 'pulse',
    }

    analytics_caches.mark_cache_updated('last_updated', now + timedelta(seconds=1))
    assert {item['key'] for item in analytics_caches.stale_caches()} == {
        'standings', 'records', 'pulse',
    }


def test_cache_without_timestamp_is_stale_when_dirty():
    now = timezone.now()
    analytics_caches.mark_caches_dirty(now)

    assert {item['key'] for item in analytics_caches.stale_caches()} == {
        'ratings', 'standings', 'records', 'pulse',
    }


def test_race_result_signal_marks_caches_dirty():
    assert not AnalyticsMetadata.objects.filter(key=analytics_caches.DIRTY_KEY).exists()

    mark_analytics_caches_dirty(sender=RaceResult, instance=None)

    assert AnalyticsMetadata.objects.filter(key=analytics_caches.DIRTY_KEY).exists()


def test_dashboard_reports_stale_caches():
    now = timezone.now()
    _mark_all_updated(now - timedelta(hours=1))
    analytics_caches.mark_caches_dirty(now)

    items = {item['label']: item for item in data.attention_items(now)}
    item = items['Устаревшие кэши аналитики']
    assert item['count'] == 4
    assert item['level'] == 'warn'
    assert item['digest'] is False
    assert health.check_analytics_caches()[1] == 'warn'
    assert 'Рейтинги' in health.check_analytics_caches()[2]
