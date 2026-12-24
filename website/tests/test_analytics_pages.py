"""Раздел «Аналитика»: матрица, сравнение шасси, погода; удалённые разделы."""
import datetime as dt
import json
from pathlib import Path

import pytest
from django.conf import settings
from django.test import Client
from django.utils import timezone
from wagtail.models import Locale
from wagtail.models import Page
from wagtail.models import Site

from website.models import Chassis
from website.models import Driver
from website.models import EventOccurrence
from website.models import EventPage
from website.models import RaceClass
from website.models import RaceClassResultGroup
from website.models import RaceResult
from website.models import Track


@pytest.fixture
def analytics_world(db):
    Locale.objects.get_or_create(language_code='ru')
    root = Page.get_first_root_node() or Page.add_root(title='Root', slug='root')
    Site.objects.create(
        hostname='testserver', root_page=root, is_default_site=True
    )

    track = Track.objects.create(name='Трасса А', slug='track-a', live=True)
    chassis_a = Chassis.objects.create(name='Birel ART', slug='birel-art')
    chassis_b = Chassis.objects.create(name='Tony Kart', slug='tony-kart')
    mini = RaceClass.objects.create(name='RM Mini', sort_order=1)
    junior = RaceClass.objects.create(name='RM Junior', sort_order=2)

    when = timezone.make_aware(dt.datetime(2026, 9, 1, 9))
    event = root.add_child(instance=EventPage(
        title='5 этап', slug='5-etap', track=track, live=True,
        first_published_at=when,
    ))
    EventOccurrence.objects.create(event=event, start=when, end=when)

    group = RaceClassResultGroup.objects.create(page=event, race_class=mini)
    driver = Driver.objects.create(
        first_name='Анна', last_name='Пилот', slug='anna-pilot',
    )

    # Birel ART: 4 победы из 5 стартов = 80% (> 50 — проверка шкалы)
    for position in (1, 1, 1, 1, 2):
        RaceResult.objects.create(
            group=group, driver=driver, chassis_new=chassis_a,
            position=position, points=10,
        )
    # Tony Kart: 1 победа из 5 стартов = 20%
    for position in (1, 2, 2, 3, 4):
        RaceResult.objects.create(
            group=group, driver=driver, chassis_new=chassis_b,
            position=position, points=5,
        )

    return {
        'track': track, 'chassis_a': chassis_a, 'chassis_b': chassis_b,
        'mini': mini, 'junior': junior, 'event': event, 'driver': driver,
        'group': group,
    }


def test_empty_class_means_all_classes_in_weather(analytics_world):
    mini = analytics_world['mini']
    resp = Client().get('/weather-impact/?class=')
    assert resp.status_code == 200
    assert resp.context['selected_class_id'] is None
    assert 'все классы' in resp.content.decode()

    resp = Client().get('/weather-impact/')
    assert resp.context['selected_class_id'] == mini.id


def test_matrix_page_renders_heat_scale_above_50(analytics_world):
    resp = Client().get('/matrix/')
    assert resp.status_code == 200
    html = resp.content.decode()
    # 4 победы из 5 = 80%; раньше для 51..100 класса .win-rate-* не было
    assert '--heat: 80%' in html
    assert 'win-rate-80' not in html
    assert 'class="an-heat__btn"' in html
    assert f'?class={analytics_world["mini"].id}' in html


def test_matrix_cell_api_returns_details(analytics_world):
    resp = Client().get('/api/v2/api/matrix-cell/', {
        'chassis': 'birel-art',
        'track': analytics_world['track'].id,
        'class': analytics_world['mini'].id,
    })
    assert resp.status_code == 200
    data = json.loads(resp.content)
    assert data['chassis'] == 'Birel ART'
    assert data['track'] == 'Трасса А'
    assert data['total'] == 5
    assert data['wins'] == 4
    assert data['win_rate'] == 80.0
    assert data['top_drivers'][0]['name'] == 'Анна Пилот'


def test_compare_page_empty_and_selected(analytics_world):
    resp = Client().get('/compare/')
    assert resp.status_code == 200
    html = resp.content.decode()
    assert 'Выберите два шасси' in html

    resp = Client().get('/compare/', {
        'chassis1': 'birel-art', 'chassis2': 'tony-kart',
    })
    assert resp.status_code == 200
    html = resp.content.decode()
    assert resp.context['stats1']['win_rate'] == 80.0
    assert resp.context['stats2']['win_rate'] == 20.0
    assert 'лидер' in html
    assert '?chassis1=birel-art&amp;chassis2=tony-kart&amp;class=' in html
    # дельта: первое шасси минус второе (80% - 20% = +60 п.п.)
    assert resp.context['deltas']['win_rate'] == 60.0
    import re
    assert re.search(r'Δ \+60[.,]0 п\.п\.', html)
    # перекрёстные ссылки на разделы аналитики
    assert 'href="/matrix/"' in html and 'href="/weather-impact/"' in html


def test_compare_same_chassis_rejected(analytics_world):
    resp = Client().get('/compare/', {
        'chassis1': 'birel-art', 'chassis2': 'birel-art',
    })
    assert resp.status_code == 200
    assert resp.context['chassis2'] is None
    assert 'Нельзя сравнивать шасси само с собой' in resp.content.decode()


def test_compare_unknown_chassis_shows_notice(analytics_world):
    resp = Client().get('/compare/', {
        'chassis1': 'nope', 'chassis2': 'tony-kart',
    })
    assert resp.status_code == 200
    assert resp.context['chassis1'] is None
    assert 'Шасси 1 не найдено' in resp.content.decode()


def test_analytics_pages_have_seo(analytics_world):
    for url in ('/matrix/', '/compare/', '/weather-impact/'):
        resp = Client().get(url)
        assert resp.status_code == 200, url
        html = resp.content.decode()
        assert '<title>' in html, url
        assert 'Gripline</title>' in html, url
        assert 'name="description"' in html, url
        assert 'rel="canonical"' in html, url


def test_analytics_pages_do_not_leak_template_comments(analytics_world):
    """Многострочные {# ... #} в Django не являются комментарием и попадают
    в HTML — в шаблонах должен использоваться {% comment %}...{% endcomment %}."""
    for url in ('/matrix/', '/compare/', '/weather-impact/'):
        html = Client().get(url).content.decode()
        assert '{#' not in html, url
        assert '#}' not in html, url


def test_analytics_header_include_and_titles(analytics_world):
    import re

    resp = Client().get('/weather-impact/')
    html = resp.content.decode()
    assert '<h1 class="an-title">Погода</h1>' in html
    assert re.search(
        r'<a href="/weather-impact/"[^>]*is-active[^>]*>Погода</a>', html
    )
    assert 'href="/compare/"' in html and 'href="/matrix/"' in html

    resp = Client().get('/matrix/')
    html = resp.content.decode()
    assert re.search(
        r'<a href="/matrix/"[^>]*is-active[^>]*>Матрица</a>', html
    )


def test_removed_analytics_pages_return_404(analytics_world):
    assert Client().get('/tyre-analysis/').status_code == 404
    assert Client().get('/engine-list/').status_code == 404
    assert Client().get('/engines-list/birel/').status_code == 404


TEMPLATES = [
    'coderedcms/snippets/chassis_track_matrix.html',
    'coderedcms/snippets/compare_page.html',
    'coderedcms/snippets/weather_impact.html',
    'includes/class_nav.html',
    'includes/analytics_header.html',
]


@pytest.mark.parametrize('rel_path', TEMPLATES)
def test_analytics_templates_have_no_hardcoded_hex(rel_path):
    path = Path(settings.BASE_DIR) / 'website' / 'templates' / rel_path
    text = path.read_text(encoding='utf-8')
    import re
    hexes = re.findall(r'#[0-9a-fA-F]{3,6}\b', text)
    assert hexes == [], f'{rel_path}: найдены hex-цвета {hexes}'


@pytest.mark.parametrize('rel_path', TEMPLATES)
def test_analytics_templates_have_no_emoji(rel_path):
    path = Path(settings.BASE_DIR) / 'website' / 'templates' / rel_path
    text = path.read_text(encoding='utf-8')
    import re
    emoji = re.findall(
        '[\U0001F300-\U0001FAFF\u2600-\u27BF]', text
    )
    assert emoji == [], f'{rel_path}: найдены emoji {emoji}'
