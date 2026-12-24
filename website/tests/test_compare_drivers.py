"""Страница сравнения пилотов: только общие классы, класс выбирается явно."""
import datetime as dt
import json

import pytest
from django.test import Client
from django.utils import timezone
from wagtail.models import Locale
from wagtail.models import Page
from wagtail.models import Site

from website.models import Driver
from website.models import EventOccurrence
from website.models import EventPage
from website.models import RaceClass
from website.models import RaceClassResultGroup
from website.models import RaceResult
from website.models import Track
from website.views.stats import get_driver_stats


@pytest.fixture
def world(db):
    Locale.objects.get_or_create(language_code='ru')
    root = Page.get_first_root_node() or Page.add_root(title='Root', slug='root')
    Site.objects.create(hostname='testserver', root_page=root, is_default_site=True)
    track = Track.objects.create(name='Трасса А', slug='track-a', live=True)
    mini = RaceClass.objects.create(name='RM Mini', sort_order=1)
    junior = RaceClass.objects.create(name='RM Junior', sort_order=2)
    senior = RaceClass.objects.create(name='RM Senior', sort_order=3)
    only_a = RaceClass.objects.create(name='RM SoloA', sort_order=4)
    a = Driver.objects.create(first_name='Анна', last_name='Пилот', slug='anna-pilot')
    b = Driver.objects.create(first_name='Борис', last_name='Пилот', slug='boris-pilot')
    c = Driver.objects.create(first_name='Виктор', last_name='Пилот', slug='viktor-pilot')
    no_races = Driver.objects.create(first_name='Без', last_name='Стартов', slug='no-races')

    when = timezone.make_aware(dt.datetime(2026, 9, 1, 9))
    page = root.add_child(instance=EventPage(
        title='5 этап', slug='5-etap', track=track, live=True,
        first_published_at=when,
    ))
    EventOccurrence.objects.create(event=page, start=when, end=when)
    g_mini = RaceClassResultGroup.objects.create(page=page, race_class=mini)
    g_junior = RaceClassResultGroup.objects.create(page=page, race_class=junior)
    g_senior = RaceClassResultGroup.objects.create(page=page, race_class=senior)
    g_only_a = RaceClassResultGroup.objects.create(page=page, race_class=only_a)
    RaceResult.objects.create(group=g_mini, driver=a, position=1)
    RaceResult.objects.create(group=g_mini, driver=b, position=2)
    RaceResult.objects.create(group=g_junior, driver=a, position=2)
    RaceResult.objects.create(group=g_junior, driver=b, position=1)
    RaceResult.objects.create(group=g_senior, driver=c, position=1)
    RaceResult.objects.create(group=g_only_a, driver=a, position=1)
    return {'a': a, 'b': b, 'c': c, 'no_races': no_races,
            'mini': mini, 'junior': junior, 'senior': senior, 'only_a': only_a,
            'g_mini': g_mini, 'g_junior': g_junior, 'g_senior': g_senior,
            'page': page}


def test_only_shared_classes_buttons(world):
    a, b = world['a'], world['b']
    mini, junior, senior = world['mini'], world['junior'], world['senior']
    resp = Client().get('/compare-drivers/', {'driver1': a.pk, 'driver2': b.pk})
    html = resp.content.decode()
    assert {c.name for c in resp.context['shared_classes']} == {'RM Mini', 'RM Junior'}
    assert f'class={mini.pk}"' in html and f'class={junior.pk}"' in html
    assert f'class={senior.pk}"' not in html
    assert 'Выберите класс для сравнения' in html


def test_selected_class_filters_statistics(world):
    a, b, mini = world['a'], world['b'], world['mini']
    resp = Client().get('/compare-drivers/', {'driver1': a.pk, 'driver2': b.pk, 'class': mini.pk})
    assert resp.status_code == 200
    stats1 = resp.context['stats1']
    stats2 = resp.context['stats2']
    assert stats1['total_starts'] == 1 and stats1['wins'] == 1
    assert stats2['total_starts'] == 1 and stats2['wins'] == 0
    assert [t['name'] for t in stats1['track_stats']] == ['Трасса А']
    assert resp.context['h2h']['meetings'] == 1 and resp.context['h2h']['d1_wins'] == 1
    assert resp.context['common_races_count'] == 1
    assert 'Общих заездов нет' not in resp.content.decode()


def test_class_without_shared_start_resets_second_driver(world):
    a, b, only_a = world['a'], world['b'], world['only_a']
    resp = Client().get('/compare-drivers/', {'driver1': a.pk, 'driver2': b.pk, 'class': only_a.pk})
    assert resp.status_code == 200
    assert resp.context['driver1'].pk == a.pk
    assert resp.context['driver2'] is None
    assert 'У второго пилота нет результатов в выбранном классе' in resp.content.decode()


def test_same_driver_rejected(world):
    a = world['a']
    resp = Client().get('/compare-drivers/', {'driver1': a.pk, 'driver2': a.pk})
    assert resp.status_code == 200
    assert resp.context['driver2'] is None
    assert 'Нельзя сравнивать пилота с самим собой' in resp.content.decode()


def test_missing_driver_id_returns_page_not_404(world):
    a = world['a']
    resp = Client().get('/compare-drivers/', {'driver1': a.pk, 'driver2': 999999})
    assert resp.status_code == 200
    assert resp.context['driver2'] is None
    assert 'Пилот 2 не найден' in resp.content.decode()


def test_drivers_without_common_class_show_message(world):
    a, c = world['a'], world['c']
    resp = Client().get('/compare-drivers/', {'driver1': a.pk, 'driver2': c.pk})
    text = resp.content.decode()
    assert resp.status_code == 200
    assert 'У выбранных пилотов нет общих классов для сравнения' in text
    assert resp.context['shared_classes'] == []


def test_driver_data_only_contains_pilots_with_classes_and_is_json_safe(world):
    a, no_races = world['a'], world['no_races']
    resp = Client().get('/compare-drivers/', {'driver1': a.pk})
    text = resp.content.decode()
    assert 'id="compareDriversData"' in text
    payload = json.loads(text.split('id="compareDriversData"', 1)[1].split('>', 1)[1].split('</script>', 1)[0])
    ids = {row['id'] for row in payload}
    assert a.pk in ids and no_races.pk not in ids
    assert 'onclick=' not in text


@pytest.mark.django_db
def test_get_driver_stats_without_results_uses_global_count():
    first = Driver.objects.create(first_name='Иван', last_name='Первый', slug='ivan-pervyy')
    second = Driver.objects.create(first_name='Пётр', last_name='Второй', slug='petr-vtoroy')
    stats = get_driver_stats(first, None, [first, second], second)
    assert stats['total_starts'] == 0
    assert stats['wins'] == 0
    assert stats['podiums'] == 0


def test_common_class_without_common_races_shows_warning(world):
    from website.models import RaceClassResultGroup
    a, mini, page = world['a'], world['mini'], world['page']
    other = Driver.objects.create(first_name='Другой', last_name='Пилот', slug='other-pilot')
    group = RaceClassResultGroup.objects.create(page=page, race_class=mini)
    RaceResult.objects.create(group=group, driver=other, position=1)
    resp = Client().get('/compare-drivers/', {'driver1': a.pk, 'driver2': other.pk, 'class': mini.pk})
    html = resp.content.decode()
    assert resp.status_code == 200
    assert resp.context['common_races_count'] == 0
    assert resp.context['h2h'] is None
    assert resp.context['stats1']['total_starts'] == 1
    assert 'Общих заездов нет.' in html
    assert 'не встречались в одном заезде' in html


def test_missing_city_shows_nothing(world):
    a, b = world['a'], world['b']
    resp = Client().get('/compare-drivers/', {'driver1': a.pk, 'driver2': b.pk})
    html = resp.content.decode()
    assert resp.status_code == 200
    assert 'город?' not in html
    assert 'Город не указан' not in html
    cities = {d['id']: d['city'] for d in resp.context['drivers_data']}
    assert cities[a.pk] == '' and cities[b.pk] == ''
