"""Место пилота на его странице совпадает с таблицей /top/drivers/ (18.10.2026).

Раньше страница пилота считала место по всем пилотам класса, а таблица — без давно
не выступавших: другая медиана для сглаживания и лишние пилоты выше → №4 в таблице,
№5 на странице.
"""
from datetime import date
from datetime import timedelta

import pytest

from website.models import Driver
from website.models import RaceClass
from website.views import _class_ranking_entries


pytestmark = pytest.mark.django_db


def _driver(name, score, starts, days_ago, klass):
    last = (date.today() - timedelta(days=days_ago)).isoformat()
    return Driver.objects.create(
        first_name=name, last_name=name, slug=name.lower(),
        rating_by_class={str(klass.id): {'score': score, 'starts': starts, 'last_race_date': last}})


def test_inactive_drivers_do_not_shift_places():
    klass = RaceClass.objects.create(name='RM Mini')
    _driver('Лидер', 3.0, 15, 10, klass)
    best_few = _driver('Новичок', 3.0, 7, 10, klass)
    _driver('Середняк', 1.8, 14, 10, klass)
    _driver('Слабый', 0.5, 14, 10, klass)
    for i in range(5):  # давно не выступали: в таблице их нет
        _driver(f'Ушедший{i}', -1.0, 14, 800, klass)

    entries = _class_ranking_entries(klass.id, Driver.objects.all(), keep_driver_id=best_few.id)
    assert all(not e['inactive'] for e in entries)
    assert len(entries) == 4
    assert [e['full_name'].split()[0] for e in entries] == ['Лидер', 'Новичок', 'Середняк', 'Слабый']


def test_inactive_driver_gets_virtual_place_without_moving_others():
    klass = RaceClass.objects.create(name='RM Micro')
    _driver('Первый', 3.0, 15, 10, klass)
    _driver('Второй', 1.0, 15, 10, klass)
    gone = _driver('Ушедший', 2.0, 15, 800, klass)

    entries = _class_ranking_entries(klass.id, Driver.objects.all(), keep_driver_id=gone.id)
    by_name = {e['full_name'].split()[0]: e for e in entries}
    assert by_name['Ушедший']['inactive'] is True
    assert by_name['Ушедший']['rank'] == 2
    assert by_name['Первый']['rank'] == 1 and by_name['Второй']['rank'] == 2
    assert by_name['Ушедший']['total'] == 2

    # без keep_driver_id неактивного нет вовсе
    assert 'Ушедший' not in {e['full_name'].split()[0] for e in _class_ranking_entries(klass.id, Driver.objects.all())}


def test_no_absence_penalty_before_first_start_in_class():
    """Пилот перешёл в класс позже — этапы класса до его дебюта не считаются пропусками."""
    from types import SimpleNamespace

    import pandas as pd

    from website.management.commands.update_ratings import Command

    settings = SimpleNamespace(inactive_threshold_days=365, lambda_active=0.8, lambda_inactive=2.0)
    def d(s):
        return pd.Timestamp(s)
    df = pd.DataFrame([
        # этап 1 — новичка ещё нет в классе
        {'group_id': 1, 'driver_id': 10, 'position': 1, 'date': d('2026-03-01')},
        {'group_id': 1, 'driver_id': 11, 'position': 2, 'date': d('2026-03-01')},
        # этап 2 — дебют новичка (20)
        {'group_id': 2, 'driver_id': 20, 'position': 1, 'date': d('2026-05-01')},
        {'group_id': 2, 'driver_id': 10, 'position': 2, 'date': d('2026-05-01')},
        {'group_id': 2, 'driver_id': 11, 'position': 3, 'date': d('2026-05-01')},
        # этап 3 — новичок пропустил
        {'group_id': 3, 'driver_id': 10, 'position': 1, 'date': d('2026-07-01')},
        {'group_id': 3, 'driver_id': 11, 'position': 2, 'date': d('2026-07-01')},
    ])
    comps = Command()._create_class_comparisons(df, 'driver', settings)
    losses = comps[comps['loser_id'] == 20]
    assert set(losses['group_id']) == {3}, 'до дебюта (этап 1) штрафа нет, после (этап 3) — есть'


def test_few_starts_not_in_table_but_shown_on_own_page():
    """Меньше min_starts_display стартов — нет в таблице, на своей странице «мало стартов»."""
    klass = RaceClass.objects.create(name='RM Junior')
    for i in range(5):
        _driver(f'Опытный{i}', 1.0 - i / 10, 10, 10, klass)
    rookie = _driver('Новичок', 5.0, 1, 10, klass)

    table = _class_ranking_entries(klass.id, Driver.objects.all())
    assert len(table) == 5 and rookie.id not in {e['driver_id'] for e in table}

    own = _class_ranking_entries(klass.id, Driver.objects.all(), keep_driver_id=rookie.id)
    me = next(e for e in own if e['driver_id'] == rookie.id)
    assert me['inactive'] is True and me['out_reason'] == 'few_starts'
    assert me['total'] == 5


def test_small_class_shows_everyone_when_nobody_has_enough_starts():
    """Микро, 4Т, E-10: у всех по 1–2 старта — таблица не должна пустеть."""
    klass = RaceClass.objects.create(name='4Т Дети')
    for i in range(4):
        _driver(f'Малыш{i}', 1.0 - i / 10, 2, 10, klass)
    assert len(_class_ranking_entries(klass.id, Driver.objects.all())) == 4


def test_transfer_prior_is_place_in_previous_class():
    """Лидер прошлого класса получает долю 1.0, только что начавший — без опоры."""
    from datetime import date as _d

    from website.management.commands.update_ratings import Command

    bt = {1: {10: 3.0, 11: 1.0, 12: 0.0}, 2: {10: 0.5, 13: 1.0}}
    spans = {
        10: {1: (_d(2025, 3, 1), _d(2025, 9, 1), 5), 2: (_d(2026, 3, 1), _d(2026, 5, 1), 1)},
        11: {1: (_d(2025, 3, 1), _d(2025, 9, 1), 5)},
        12: {1: (_d(2025, 3, 1), _d(2025, 9, 1), 5)},
        13: {2: (_d(2026, 3, 1), _d(2026, 5, 1), 3), 1: (_d(2026, 3, 1), _d(2026, 3, 1), 1)},
    }
    priors = Command.transfer_priors(bt, bt, spans)
    assert priors == {(10, 2): (1.0, 1)}, 'у 13 в классе 1 один старт и тот же день — не переход'


def test_level_ignores_absences_after_leaving_class():
    """Уровень для перехода — без виртуальных поражений: ушедший лидер остаётся лидером."""
    from types import SimpleNamespace

    import pandas as pd

    from website.management.commands.update_ratings import Command

    settings = SimpleNamespace(lambda_active=0.8)
    d = pd.Timestamp
    df = pd.DataFrame([
        {'group_id': 1, 'driver_id': 10, 'position': 1, 'date': d('2025-03-01')},
        {'group_id': 1, 'driver_id': 11, 'position': 2, 'date': d('2025-03-01')},
        {'group_id': 2, 'driver_id': 11, 'position': 1, 'date': d('2026-03-01')},
        {'group_id': 2, 'driver_id': 12, 'position': 2, 'date': d('2026-03-01')},
    ])
    level = Command()._create_class_comparisons(df, 'driver', settings, level_only=True)
    assert not (level['loser_id'] == 10).any()
    assert set(level['weight'].round(6)) == {0.5}, 'без затухания'
    full = Command()._create_class_comparisons(df, 'driver', settings)
    assert (full['loser_id'] == 10).any()


def test_transferred_leader_starts_above_middle():
    """Лидер прошлого класса с одним стартом в новом стоит выше середины, а не на ней."""
    from website.models import AnalyticsSettings
    klass = RaceClass.objects.create(name='RM Junior')
    for i in range(5):
        _driver(f'Опытный{i}', 2.0 - i / 2, 10, 10, klass)  # медиана 1.0
    newcomer = _driver('Переход', 1.0, 1, 10, klass)
    rbc = newcomer.rating_by_class
    rbc[str(klass.id)]['prior_pct'] = 1.0
    newcomer.rating_by_class = rbc
    newcomer.save()

    s = AnalyticsSettings.get()
    s.class_transfer_weight = 0.0
    s.save()
    own = _class_ranking_entries(klass.id, Driver.objects.all(), keep_driver_id=newcomer.id)
    middle = next(e for e in own if e['driver_id'] == newcomer.id)['rank']

    s.class_transfer_weight = 0.5
    s.save()
    own = _class_ranking_entries(klass.id, Driver.objects.all(), keep_driver_id=newcomer.id)
    lifted = next(e for e in own if e['driver_id'] == newcomer.id)['rank']
    assert lifted < middle


def test_team_ratings_use_class_table_scores(monkeypatch):
    """Командный рейтинг берёт балл пилота из таблицы класса (раньше у всех было 50)."""
    import datetime as dt

    from django.test import RequestFactory
    from django.utils import timezone
    from wagtail.models import Locale
    from wagtail.models import Page

    from website import views
    from website.models import EventOccurrence
    from website.models import EventPage
    from website.models import RaceClassResultGroup
    from website.models import RaceResult
    from website.models import Team
    from website.models import Track

    klass = RaceClass.objects.create(name='RM Senior')
    strong = [_driver(f'Сильный{i}', 3.0 - i / 10, 10, 10, klass) for i in range(3)]
    weak = [_driver(f'Слабый{i}', -1.0 - i / 10, 10, 10, klass) for i in range(3)]
    t_strong = Team.objects.create(name='Быстрые', slug='fast')
    t_weak = Team.objects.create(name='Медленные', slug='slow')
    teams = {d.id: t_strong.id for d in strong} | {d.id: t_weak.id for d in weak}
    # Колонки классов строятся по фактическим результатам за команду
    # (fix 05.12.2026) — даём каждому пилоту старт за его команду.
    Locale.objects.get_or_create(language_code='ru')
    root = Page.get_first_root_node() or Page.add_root(title='Root', slug='root-scores')
    track = Track.objects.create(name='Scores track', slug='scores-track', live=True)
    when = timezone.make_aware(dt.datetime(2026, 9, 1, 9))
    page = root.add_child(instance=EventPage(
        title='ev-scores', slug='ev-scores', track=track, live=True,
        first_published_at=when))
    EventOccurrence.objects.create(event=page, start=when, end=when)
    grp = RaceClassResultGroup.objects.create(page=page, race_class=klass)
    for d in strong:
        RaceResult.objects.create(group=grp, driver=d, team=t_strong, position=1, points=25)
    for d in weak:
        RaceResult.objects.create(group=grp, driver=d, team=t_weak, position=10, points=5)
    # После разбиения website/views на пакет функция живёт в website.views.stats
    # и берёт render/Site/помощники из глобалей своего модуля.
    stats_views = views.stats
    monkeypatch.setattr(stats_views, '_compute_driver_current_teams', lambda: teams)
    captured = {}
    monkeypatch.setattr(stats_views, 'render', lambda req, tpl, ctx: captured.update(ctx))
    monkeypatch.setattr(stats_views.Site, 'find_for_request',
                        staticmethod(lambda *a, **kw: None))

    views.team_ratings_view(RequestFactory().get('/team-ratings/'))
    rows = captured['team_rows']
    assert [r['team'].name for r in rows] == ['Быстрые', 'Медленные']
    assert rows[0]['avg_score'] > 80 and rows[1]['avg_score'] < 20


def test_team_ratings_shows_only_classes_raced_for_this_team(monkeypatch):
    """Пилот отображается в команде только в классах, где стартовал ЗА НЕЁ.

    Репорт 05.12.2026: Дмитрий Романов перешёл из SNC (где ехал Микро и Мини)
    в Sokol (Мини) — на странице /team-ratings/ он показывался в Sokol в обоих
    классах, потому что классы брались из rating_by_class (история по всем
    командам), а не из фактических результатов за команду.
    """
    import datetime as dt

    from django.test import RequestFactory
    from django.utils import timezone
    from wagtail.models import Locale
    from wagtail.models import Page

    from website import views
    from website.models import EventOccurrence
    from website.models import EventPage
    from website.models import RaceClassResultGroup
    from website.models import RaceResult
    from website.models import Team
    from website.models import Track

    Locale.objects.get_or_create(language_code='ru')
    root = Page.get_first_root_node() or Page.add_root(title='Root', slug='root-tr')
    track = Track.objects.create(name='TR track', slug='tr-track', live=True)
    micro = RaceClass.objects.create(name='RM Micro')
    mini = RaceClass.objects.create(name='RM Mini')

    d = _driver('Романов', 2.0, 10, 10, mini)
    rbc = dict(d.rating_by_class)
    rbc[str(micro.id)] = {'score': 1.0, 'starts': 8,
                          'last_race_date': (date.today() - timedelta(days=60)).isoformat()}
    d.rating_by_class = rbc
    d.save()

    snc = Team.objects.create(name='SNC', slug='snc')
    sokol = Team.objects.create(name='Sokol Racing Junior', slug='sokol')

    def result(team, klass, when):
        page = root.add_child(instance=EventPage(
            title=f'ev-{team.slug}-{klass.id}', slug=f'ev-{team.slug}-{klass.id}',
            track=track, live=True, first_published_at=when))
        EventOccurrence.objects.create(event=page, start=when, end=when)
        grp = RaceClassResultGroup.objects.create(page=page, race_class=klass)
        RaceResult.objects.create(group=grp, driver=d, team=team, position=1, points=25)

    old = timezone.make_aware(dt.datetime(2026, 6, 1, 9))
    new = timezone.make_aware(dt.datetime(2026, 9, 1, 9))
    result(snc, micro, old)   # Микро — только за старую команду
    result(snc, mini, old)
    result(sokol, mini, new)  # последний старт → текущая команда Sokol

    stats_views = views.stats
    captured = {}
    monkeypatch.setattr(stats_views, 'render', lambda req, tpl, ctx: captured.update(ctx))
    monkeypatch.setattr(stats_views.Site, 'find_for_request',
                        staticmethod(lambda *a, **kw: None))

    views.team_ratings_view(RequestFactory().get('/team-ratings/'))

    sokol_row = next(r for r in captured['team_rows'] if r['team'].id == sokol.id)
    classes = {c['name']: c for c in sokol_row['classes']}
    assert 'RM Mini' in classes
    assert 'RM Micro' not in classes  # за Sokol в Микро не стартовал
    assert [x['driver'].id for x in classes['RM Mini']['drivers']] == [d.id]

    # Контроль: текущая команда пилота — Sokol, в SNC он не попадает вовсе.
    assert all(r['team'].id != snc.id for r in captured['team_rows'])
