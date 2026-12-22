"""Кнопка и API «Ход гонки»: неполные серии кругов не должны открывать пустой виджет."""
import pytest
from django.test import Client
from wagtail.models import Locale
from wagtail.models import Page

from website.models import Driver
from website.models import EventPage
from website.models import LapPosition
from website.models import RaceClass
from website.models import RaceClassResultGroup
from website.models import RaceResult
from website.models import Track


@pytest.fixture
def lap_group(db):
    Locale.objects.get_or_create(language_code='ru')
    root = Page.get_first_root_node() or Page.add_root(title='Root', slug='root')
    track = Track.objects.create(name='Тестовая трасса', slug='test-track', live=True)
    klass = RaceClass.objects.create(name='RM Mini')
    page = root.add_child(instance=EventPage(title='5 этап', slug='5-etap', track=track))
    group = RaceClassResultGroup.objects.create(page=page, race_class=klass)
    full = Driver.objects.create(first_name='Полный', last_name='Пилот', slug='full-pilot')
    partial = Driver.objects.create(first_name='Неполный', last_name='Пилот', slug='partial-pilot')
    RaceResult.objects.create(group=group, driver=full, race_number='7', position=1)
    RaceResult.objects.create(group=group, driver=partial, race_number='4', position=2)
    for lap in range(3):
        LapPosition.objects.create(group=group, driver=full, session_type='final', lap=lap, position=1)
    for lap in range(2):
        LapPosition.objects.create(group=group, driver=partial, session_type='final', lap=lap, position=2)
    return group, full, partial


def test_lap_chart_race_numbers_only_full_series(lap_group):
    group, full, partial = lap_group
    assert group.lap_chart_race_numbers() == {'7'}


def test_lap_chart_api_returns_only_button_visible_drivers(lap_group):
    group, full, partial = lap_group
    resp = Client().get(f'/api/v2/lap-chart/{group.pk}/?session=final')
    assert resp.status_code == 200
    data = resp.json()
    assert data['stages'] == 2
    assert [d['num'] for d in data['drivers']] == [7]
    assert data['drivers'][0]['name'] == full.full_name
    assert '4' not in group.lap_chart_race_numbers()


def test_lap_chart_race_numbers_empty_without_final_positions(db):
    Locale.objects.get_or_create(language_code='ru')
    root = Page.get_first_root_node() or Page.add_root(title='Root', slug='root')
    track = Track.objects.create(name='Тестовая трасса 2', slug='test-track-2', live=True)
    klass = RaceClass.objects.create(name='RM Mini 2')
    page = root.add_child(instance=EventPage(title='6 этап', slug='6-etap', track=track))
    group = RaceClassResultGroup.objects.create(page=page, race_class=klass)
    driver = Driver.objects.create(first_name='Пилот', last_name='Без финала', slug='no-final')
    RaceResult.objects.create(group=group, driver=driver, race_number='3', position=1)
    LapPosition.objects.create(group=group, driver=driver, session_type='pre_final', lap=0, position=1)
    assert group.lap_chart_race_numbers() == set()
