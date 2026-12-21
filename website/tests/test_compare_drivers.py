import pytest

from website.models import Driver
from website.views.stats import get_driver_stats


pytestmark = pytest.mark.django_db


def test_get_driver_stats_without_results_uses_global_count():
    first = Driver.objects.create(first_name='Иван', last_name='Первый', slug='ivan-pervyy')
    second = Driver.objects.create(first_name='Пётр', last_name='Второй', slug='petr-vtoroy')

    stats = get_driver_stats(first, None, [first, second], second)

    assert stats['total_starts'] == 0
    assert stats['wins'] == 0
    assert stats['podiums'] == 0
