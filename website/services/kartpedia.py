"""Публичные данные Kartpedia из существующего реестра результатов."""

from django.db import models


def _public_result_events(race_class):
    from organizers.models import Championship as OrganizerChampionship
    from organizers.models import Stage as OrganizerStage
    from website.models import EventPage

    events = (
        EventPage.objects.live().public()
        .filter(
            race_class_groups__race_class=race_class,
            race_class_groups__class_results__isnull=False,
        )
        .distinct()
    )
    hidden_paths = list(
        OrganizerStage.objects.filter(
            is_published=False,
            wagtail_page__isnull=False,
        ).values_list("wagtail_page__path", flat=True)
    )
    hidden_paths += list(
        OrganizerChampionship.objects.filter(
            models.Q(is_published=False) | models.Q(is_demo=True),
            wagtail_page__isnull=False,
        ).values_list("wagtail_page__path", flat=True)
    )
    return [
        event for event in events
        if not any(event.path.startswith(path) for path in hidden_paths)
    ]


def championships_for_class(race_class, events=None):
    from django.db.models import Q
    from wagtail.models import Page

    from organizers.models import Championship as OrganizerChampionship
    from website.models import ChampionshipPage

    if events is None:
        events = _public_result_events(race_class)
    ancestor_paths = {
        event.path[:-cut]
        for event in events
        for cut in range(Page.steplen, len(event.path), Page.steplen)
    }
    organizer_page_ids = OrganizerChampionship.objects.filter(
        race_classes=race_class,
        is_published=True,
        is_demo=False,
        wagtail_page__isnull=False,
    ).values_list("wagtail_page_id", flat=True)
    return (
        ChampionshipPage.objects.live().public()
        .filter(Q(path__in=ancestor_paths) | Q(id__in=organizer_page_ids))
        .distinct()
        .order_by("title")
    )


def stages_for_class(race_class, events=None):
    from wagtail.models import Page

    from organizers.models import Stage as OrganizerStage
    from website.models import StagePage

    if events is None:
        events = _public_result_events(race_class)
    # Ближайший StagePage среди предков, а не только прямой родитель: события
    # под ChampionshipPage/EventIndexPage тоже должны попадать в блок этапов.
    ancestor_paths = {
        event.path[:-cut]
        for event in events
        for cut in range(Page.steplen, len(event.path), Page.steplen)
    }
    hidden_ids = OrganizerStage.objects.filter(
        is_published=False,
        wagtail_page__isnull=False,
    ).values_list("wagtail_page_id", flat=True)
    return (
        StagePage.objects.live().public()
        .filter(path__in=ancestor_paths)
        .exclude(id__in=hidden_ids)
        .order_by("-start_date")
        .distinct()
    )


def class_ids_for_championship(championship):
    from organizers.models import Championship as OrganizerChampionship
    from website.models import RaceResult

    result_ids = RaceResult.objects.filter(
        group__race_class__isnull=False,
        group__page__live=True,
        group__page__path__startswith=championship.path,
    ).values_list("group__race_class_id", flat=True)
    organizer_ids = OrganizerChampionship.objects.filter(
        wagtail_page=championship,
        is_published=True,
        is_demo=False,
    ).values_list("race_classes__id", flat=True)
    return set(result_ids) | set(organizer_ids)


def rating_for_class(race_class):
    from website.models import Driver
    from website.services.demo import without_demo
    from website.views.ratings import _class_ranking_entries

    drivers = without_demo(
        Driver.objects.filter(live=True)
        .exclude(rating_by_class={})
        .only("id", "first_name", "last_name", "slug", "photo", "rating_by_class")
    )
    return _class_ranking_entries(race_class.id, drivers)


def class_stats(race_class, events=None):
    from django.db.models import Count

    from website.models import RaceResult

    if events is None:
        events = _public_result_events(race_class)
    event_ids = [event.id for event in events]
    if not event_ids:
        return {"starts": 0, "pilots": 0}
    return RaceResult.objects.filter(
        group__race_class=race_class,
        group__page_id__in=event_ids,
    ).aggregate(
        starts=Count("id"),
        pilots=Count("driver", distinct=True),
    )
