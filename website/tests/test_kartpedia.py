from datetime import date
from datetime import timedelta
from types import SimpleNamespace

import pytest
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import IntegrityError
from django.db import transaction
from django.test import RequestFactory
from django.utils import timezone
from wagtail.coreutils import get_supported_content_language_variant
from wagtail.models import Locale
from wagtail.models import Page
from wagtail.models import Site

from website.models import ArticleIndexPage
from website.models import ArticlePage
from website.models import ChampionshipPage
from website.models import ClassSeasonRule
from website.models import Driver
from website.models import EventPage
from website.models import HomePage
from website.models import KartpediaClassIndexPage
from website.models import KartpediaClassPage
from website.models import KartpediaIndexPage
from website.models import KartSize
from website.models import RaceClass
from website.models import RaceClassResultGroup
from website.models import RaceClassTransition
from website.models import RaceResult
from website.models import StagePage
from website.models import Track
from website.models import WebPage


pytestmark = pytest.mark.django_db


@pytest.fixture
def tree(db):
    Locale.objects.get_or_create(
        language_code=get_supported_content_language_variant(settings.LANGUAGE_CODE)
    )
    root = Page.add_root(title="Root", slug="root")
    home = root.add_child(instance=HomePage(title="GripLine", slug="home", live=True))
    Site.objects.create(hostname="testserver", root_page=home, is_default_site=True)
    index = home.add_child(
        instance=KartpediaIndexPage(title="Kartpedia", slug="kartpedia", live=True)
    )
    classes = index.add_child(
        instance=KartpediaClassIndexPage(title="Классы", slug="classes", live=True)
    )
    return SimpleNamespace(root=root, home=home, index=index, classes=classes)


def add_class(tree, name, slug, *, size=None, live=True, verified=True):
    race_class = RaceClass.objects.create(name=name, kart_size=size, min_weight_kg=120)
    page = tree.classes.add_child(
        instance=KartpediaClassPage(
            title=name,
            slug=slug,
            race_class=race_class,
            summary=f"Описание {name}",
            live=live,
        )
    )
    if verified:
        add_rule(page)
    return race_class, page


def add_rule(page, **overrides):
    values = {
        "page": page,
        "season": 2026,
        "is_current": True,
        "source_url": "https://example.com/regulations/2026",
        "verified_at": date(2026, 12, 1),
    }
    values.update(overrides)
    return ClassSeasonRule.objects.create(**values)


def add_results(tree, race_class):
    web = tree.home.add_child(instance=WebPage(title="Сезон", slug="season", live=True))
    championship = web.add_child(
        instance=ChampionshipPage(title="Кубок GripLine", slug="cup", live=True)
    )
    now = timezone.now()
    track = Track.objects.create(name="Тестовый картодром", slug="test-track", live=True)
    stage = championship.add_child(
        instance=StagePage(
            title="Первый этап",
            slug="stage-1",
            start_date=now - timedelta(days=2),
            end_date=now - timedelta(days=1),
            track=track,
            live=True,
        )
    )
    event = stage.add_child(
        instance=EventPage(title="Финал Mini", slug="mini-final", track=track, live=True)
    )
    driver = Driver.objects.create(
        first_name="Иван",
        last_name="Петров",
        slug="ivan-petrov",
        live=True,
        rating_by_class={str(race_class.id): {"score": 1.25, "starts": 8}},
    )
    group = RaceClassResultGroup.objects.create(page=event, race_class=race_class)
    RaceResult.objects.create(group=group, driver=driver, position=1)
    return SimpleNamespace(
        championship=championship, stage=stage, event=event, driver=driver
    )


def test_class_page_uses_existing_race_class_and_rejects_duplicates(tree):
    race_class, page = add_class(tree, "Rotax Mini", "mini")
    assert page.race_class_id == race_class.id
    assert race_class.kartpedia_page == page
    with pytest.raises(ValidationError), transaction.atomic():
        tree.classes.add_child(
            instance=KartpediaClassPage(
                title="Дубль Mini", slug="mini-copy", race_class=race_class
            )
        )


def test_season_rule_constraints_cover_general_and_championship_rules(tree):
    _, page = add_class(tree, "Rotax Mini", "mini", verified=False)
    web = tree.home.add_child(instance=WebPage(title="Сезон", slug="season", live=True))
    championship = web.add_child(
        instance=ChampionshipPage(title="Кубок", slug="cup", live=True)
    )
    add_rule(page)
    add_rule(page, championship=championship)

    with pytest.raises(IntegrityError), transaction.atomic():
        add_rule(page, is_current=False)
    with pytest.raises(IntegrityError), transaction.atomic():
        add_rule(page, championship=championship, is_current=False)
    with pytest.raises(IntegrityError), transaction.atomic():
        add_rule(page, championship=championship, season=2025)


def test_current_and_archived_rules_require_verified_source(tree):
    _, page = add_class(tree, "Rotax Mini", "mini", verified=False)
    current = add_rule(page, age_rule="8–12 лет")
    archived = add_rule(
        page,
        season=2025,
        is_current=False,
        source_url="https://example.com/regulations/2025",
    )
    add_rule(page, season=2024, is_current=False, source_url="", verified_at=None)

    assert list(page.current_rules) == [current]
    assert list(page.archived_rules) == [archived]


def test_draft_can_be_saved_but_publish_hook_requires_verified_rule(tree, monkeypatch):
    _, page = add_class(tree, "Rotax Mini", "mini", live=False, verified=False)
    page.save_revision()
    errors = []
    monkeypatch.setattr(
        "website.wagtail_hooks.messages.error", lambda request, text: errors.append(text)
    )
    from website.wagtail_hooks import require_verified_kartpedia_rule

    request = RequestFactory().post("/admin/")
    response = require_verified_kartpedia_rule(request, page)
    assert response.status_code == 302
    assert errors

    add_rule(page)
    assert require_verified_kartpedia_rule(request, page) is None


def test_public_catalog_excludes_drafts_and_unverified_live_pages(tree, client):
    size = KartSize.objects.create(name="Mini", slug="mini")
    add_class(tree, "Rotax Mini", "rotax-mini", size=size)
    add_class(tree, "Черновик", "draft", live=False)
    _, unverified = add_class(tree, "Без регламента", "unverified", verified=False)

    assert KartpediaClassPage.public_pages().count() == 1
    html = client.get("/kartpedia/").content.decode()
    assert "Rotax Mini" in html
    assert "Черновик" not in html
    assert "Без регламента" not in html
    assert client.get(unverified.url).status_code == 404
    assert unverified.get_sitemap_urls() == []


def test_public_pages_requires_one_complete_rule(tree, client):
    """Актуальный регламент без источника и архивный с источником — это не
    проверенный актуальный регламент: страница не должна попадать в каталог,
    а её URL не должен отдавать 200."""
    _, page = add_class(tree, "Split Rule", "split-rule", verified=False)
    add_rule(page, source_url="")
    add_rule(
        page,
        season=2025,
        is_current=False,
        verified_at=date(2025, 12, 1),
        source_url="https://example.com/2025",
    )

    assert page.has_verified_current_rule is False
    assert not KartpediaClassPage.public_pages().filter(pk=page.pk).exists()
    assert client.get(page.url).status_code == 404


def test_app_only_class_is_not_public(tree, client):
    race_class, page = add_class(tree, "App Only", "app-only")
    race_class.app_only = True
    race_class.save(update_fields=["app_only"])
    page = KartpediaClassPage.objects.get(pk=page.pk)

    assert page.is_kartpedia_public is False
    assert not KartpediaClassPage.public_pages().filter(pk=page.pk).exists()
    assert client.get(page.url).status_code == 404
    assert page.get_sitemap_urls() == []
    html = client.get("/kartpedia/").content.decode()
    assert "App Only" not in html


def test_preview_new_page_without_race_class(tree):
    page = KartpediaClassPage(title="Новый класс", slug="new-class")
    request = RequestFactory().get("/kartpedia/classes/new-class/")
    request.is_preview = True

    context = page.get_context(request)

    assert context["current_rules"] == []
    assert context["class_stats"] == {"starts": 0, "pilots": 0}


def test_catalog_search_and_kart_size_filter(tree, client):
    mini = KartSize.objects.create(name="Mini", slug="mini")
    senior = KartSize.objects.create(name="Senior", slug="senior")
    add_class(tree, "Rotax Mini", "rotax-mini", size=mini)
    add_class(tree, "Rotax Senior", "rotax-senior", size=senior)

    html = client.get("/kartpedia/classes/", {"q": "mini"}).content.decode()
    assert "Rotax Mini" in html and "Rotax Senior" not in html
    html = client.get("/kartpedia/classes/", {"size": "senior"}).content.decode()
    assert "Rotax Senior" in html and "Rotax Mini" not in html


def test_championship_filter_uses_existing_results(tree, client):
    race_class, _ = add_class(tree, "Rotax Mini", "rotax-mini")
    add_class(tree, "Rotax Senior", "rotax-senior")
    results = add_results(tree, race_class)

    html = client.get(
        "/kartpedia/classes/", {"champ": results.championship.id}
    ).content.decode()
    assert "Rotax Mini" in html and "Rotax Senior" not in html


def test_class_page_collects_rules_results_rating_articles_and_transitions(tree, client):
    race_class, page = add_class(tree, "Rotax Mini", "rotax-mini")
    _, target = add_class(tree, "Rotax Junior", "rotax-junior")
    add_results(tree, race_class)
    add_rule(
        page,
        season=2025,
        is_current=False,
        source_url="https://example.com/regulations/2025",
        age_rule="Правило прошлого сезона",
    )
    RaceClassTransition.objects.create(
        page=page,
        to_class=target.race_class,
        note="Обычный вариант перехода, допуск зависит от серии.",
    )
    article_index = ArticleIndexPage(title="Матчасть", slug="tech", live=True)
    article_index.index_order_by = "-first_published_at"
    articles = tree.home.add_child(instance=article_index)
    article = articles.add_child(
        instance=ArticlePage(title="Как выбрать карт", slug="choose-kart", live=True)
    )
    page.related_articles.add(article)
    page.save()

    response = client.get(page.url)
    html = response.content.decode()
    assert response.status_code == 200
    for text in (
        "Кубок GripLine",
        "Первый этап",
        "Иван Петров",
        "Обычный вариант перехода",
        "Как выбрать карт",
        "Правило прошлого сезона",
        "Не указано в регламенте",
    ):
        assert text in html
    assert race_class.min_weight_kg == 120


def test_stage_block_finds_stage_through_intermediate_pages(tree):
    """EventPage не обязан быть прямым ребёнком StagePage: этап ищется среди
    предков, иначе события под ChampionshipPage выпадали из блока этапов."""
    from website.services.kartpedia import stages_for_class

    race_class, _ = add_class(tree, "Rotax Mini", "rotax-mini")
    now = timezone.now()
    track = Track.objects.create(name="Тестовый картодром", slug="test-track", live=True)
    stage = tree.home.add_child(
        instance=StagePage(
            title="Первый этап",
            slug="stage-1",
            start_date=now - timedelta(days=2),
            end_date=now - timedelta(days=1),
            track=track,
            live=True,
        )
    )
    championship = stage.add_child(
        instance=ChampionshipPage(title="Кубок GripLine", slug="cup", live=True)
    )
    event = championship.add_child(
        instance=EventPage(title="Финал Mini", slug="mini-final", track=track, live=True)
    )
    driver = Driver.objects.create(
        first_name="Иван", last_name="Петров", slug="ivan-petrov", live=True
    )
    group = RaceClassResultGroup.objects.create(page=event, race_class=race_class)
    RaceResult.objects.create(group=group, driver=driver, position=1)

    assert list(stages_for_class(race_class)) == [stage]


def test_transitions_do_not_link_unpublished_or_unverified_targets(tree, client):
    _, page = add_class(tree, "Rotax Mini", "rotax-mini")
    hidden_class, hidden_page = add_class(
        tree, "Скрытый Junior", "hidden-junior", verified=False
    )
    RaceClassTransition.objects.create(
        page=page, to_class=hidden_class, note="Скрытый вариант перехода"
    )
    html = client.get(page.url).content.decode()
    assert "Скрытый вариант перехода" not in html
    assert "Скрытый Junior" not in html
    assert client.get(hidden_page.url).status_code == 404


def test_transition_cannot_point_to_same_class(tree):
    race_class, page = add_class(tree, "Rotax Mini", "rotax-mini")
    transition = RaceClassTransition(
        page=page, to_class=race_class, note="Неверный переход"
    )
    with pytest.raises(ValidationError):
        transition.full_clean()


def test_organizer_championship_relation_adds_future_series(tree):
    from django.contrib.auth.models import User

    from organizers.models import Championship as OrganizerChampionship
    from organizers.models import OrganizerProfile
    from website.services.kartpedia import championships_for_class

    race_class, _ = add_class(tree, "Rotax Mini", "rotax-mini")
    web = tree.home.add_child(instance=WebPage(title="Сезон", slug="season", live=True))
    championship = web.add_child(
        instance=ChampionshipPage(title="Будущий кубок", slug="future-cup", live=True)
    )
    user = User.objects.create_user("organizer", "org@example.com", "password")
    profile = OrganizerProfile.objects.create(user=user)
    organizer_championship = OrganizerChampionship.objects.create(
        organizer=profile,
        title="Будущий кубок",
        wagtail_page=championship,
        is_published=True,
    )
    organizer_championship.race_classes.add(race_class)

    assert list(championships_for_class(race_class)) == [championship]


def test_verified_page_is_included_in_sitemap(tree):
    _, page = add_class(tree, "Rotax Mini", "rotax-mini")

    urls = page.get_sitemap_urls()

    assert urls
    assert urls[0]["location"].endswith(page.url)


def test_rule_with_document_only_source_is_verified(tree):
    from django.core.files.uploadedfile import SimpleUploadedFile
    from wagtail.documents.models import Document
    from wagtail.models import Collection

    _, page = add_class(tree, "Rotax Mini", "rotax-mini", verified=False)
    collection = Collection.get_first_root_node() or Collection.add_root(name="Root")
    document = Document.objects.create(
        title="Регламент 2026",
        file=SimpleUploadedFile("regulations-2026.txt", b"rules"),
        collection=collection,
    )
    add_rule(page, source_url="", source_document=document)

    assert page.has_verified_current_rule is True
    assert KartpediaClassPage.public_pages().filter(pk=page.pk).exists()


def test_hidden_organizer_stage_removes_event_and_stage(tree):
    from django.contrib.auth.models import User

    from organizers.models import Championship as OrganizerChampionship
    from organizers.models import OrganizerProfile
    from organizers.models import Stage as OrganizerStage
    from website.services.kartpedia import _public_result_events
    from website.services.kartpedia import stages_for_class

    race_class, _ = add_class(tree, "Rotax Mini", "rotax-mini")
    results = add_results(tree, race_class)
    user = User.objects.create_user("organizer", "org@example.com", "password")
    profile = OrganizerProfile.objects.create(user=user)
    organizer_championship = OrganizerChampionship.objects.create(
        organizer=profile,
        title="Кубок GripLine",
        slug="organizer-cup",
        wagtail_page=results.championship,
        is_published=True,
    )
    organizer_stage = OrganizerStage.objects.create(
        championship=organizer_championship,
        title="Первый этап",
        start_date=timezone.now() - timedelta(days=2),
        end_date=timezone.now() - timedelta(days=1),
        is_published=False,
    )
    # У OrganizerStage есть post_save-сигнал, который создаёт собственную
    # StagePage. Для теста скрытия привязываем существующую страницу этапа
    # через queryset.update(), минуя сигнал.
    OrganizerStage.objects.filter(pk=organizer_stage.pk).update(
        wagtail_page=results.stage
    )

    assert list(_public_result_events(race_class)) == []
    assert list(stages_for_class(race_class)) == []
