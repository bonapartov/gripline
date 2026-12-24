"""Импорт календаря 2027 в Wagtail как ЧЕРНОВИКОВ (live=False).

Запуск на сервере через manage.py shell:
    APPLY=1 DJANGO_SETTINGS_MODULE=mysite.settings.prod python manage.py shell < /tmp/import_wagtail_drafts_2027.py

Без APPLY=1 — только проверка и план (ничего не создаёт).
"""

import json
import os
import re
from collections import defaultdict
from datetime import date, datetime, time
from zoneinfo import ZoneInfo

from django.db import transaction
from django.utils.text import slugify
from unidecode import unidecode

from wagtail.models import Page
from website.models import (
    ChampionshipPage,
    EventOccurrence,
    EventPage,
    RaceClass,
    RaceClassResultGroup,
    SeasonArchivePage,
    StagePage,
)

EVENTS_PATH = "/tmp/events-2027-for-import.json"
EVENTS = json.loads(open(EVENTS_PATH, encoding="utf-8").read())
APPLY = os.environ.get("APPLY") == "1"

# --- Классы ---
CHR_CLASSES = ["Микро", "Мини", "Супер-мини", "ОК J", "ОК", "KZ", "KZ2", "KZ2 Masters"]
ROTAX_CLASSES = [
    ("Micro", "RM Micro"),
    ("Mini", "RM Mini"),
    ("Junior", "RM Junior"),
    ("Senior", "RM Senior"),
    ("DD2", "RM DD2"),
    ("DD2 Masters", "RM DD2 Masters"),
]
REGIONS_CLASSES = [
    ("РМ микро", "RM Micro"),
    ("РМ мини", "RM Mini"),
    ("РМ Юниор", "RM Junior"),
    ("РМ", "RM Senior"),
    ("DD2", "RM DD2"),
    ("Микро", "Микро"),
    ("Мини", "Мини"),
    ("Мини гр3", "Мини ГР-3"),
    ("Супер-мини", "Супер-мини"),
    ("Супер-мини гр3", "Супер-мини ГР-3"),
    ("ОК", "ОК"),
    ("ОК J", "ОК J"),
    ("KZ2", "KZ2"),
    ("KZ2 Masters", "KZ2 Masters"),
    ("4Т Дети", "4Т Дети"),
    ("4Т Юноши", "4Т Юноши"),
    ("4Т Взрослые", "4Т Взрослые"),
]


def default_classes():
    return [(name, name) for name in CHR_CLASSES]


CHAMPIONSHIPS = {
    "Чемпионат и Первенство России": {
        "title": "Чемпионат и Первенство России 2027",
        "classes": default_classes(),
    },
    "Чемпионат и Первенство России (Н)": {
        "title": "Чемпионат и Первенство России (Н) 2027",
        "classes": default_classes(),
    },
    "Серия Ротакс Макс": {
        "title": 'Первенство / Кубок РАФ "Серия Ротакс Макс" 2027',
        "classes": ROTAX_CLASSES,
    },
    "Картинг регионов": {
        "title": "Картинг регионов 2027",
        "classes": REGIONS_CLASSES,
    },
    "Всероссийские соревнования": {
        "title": "Всероссийские соревнования 2027",
        "classes": default_classes(),
    },
    "Кубок России": {
        "title": "Кубок России 2027",
        "classes": default_classes(),
    },
    "Межрегиональные соревнования": {
        "title": "Межрегиональные соревнования 2027",
        "classes": default_classes(),
    },
    "Чемпионат и Первенство ЦФО": {
        "title": "Чемпионат и Первенство ЦФО 2027",
        "classes": default_classes(),
    },
    "Чемпионат и Первенство ПФО и УФО": {
        "title": "Чемпионат и Первенство ПФО и УФО 2027",
        "classes": default_classes(),
    },
    "Чемпионат и Первенство СФО": {
        "title": "Чемпионат и Первенство СФО 2027",
        "classes": default_classes(),
    },
    "Чемпионат и Первенство ЮФО": {
        "title": "Чемпионат и Первенство ЮФО 2027",
        "classes": default_classes(),
    },
    "Чемпионат Алтайского края / Первенство Алтайского края по картингу": {
        "title": "Чемпионат и Первенство Алтайского края по картингу 2027",
        "classes": default_classes(),
    },
}

MSK = ZoneInfo("Europe/Moscow")
TRACK_RULES = [
    ("пластунка", 1),
    ("сочи", 1),
    ("грозн", 2),
    ("крепость грозная", 2),
    ("атрон", 3),
    ("мячково", 4),
    ("adm raceway", 4),
    ("аргамак", 5),
    ("богатые сабы", 5),
    ("лемар", 6),
    ("овощной", 6),
    ("мотодром арена", 8),
    ("ковров", 8),
    ("талисман", 9),
    ("зеленоград", 9),
    ("ижорец", 10),
    ("колпино", 10),
]


def match_track_id(location: str, region: str):
    s = f"{location} {region}".lower()
    for kw, tid in TRACK_RULES:
        if kw in s:
            return tid
    return None


def stage_title(ev: dict) -> str:
    st = (ev.get("stage") or "").strip()
    if st and st != "—":
        m = re.match(r"^(\d+)-й этап(.*)$", st)
        if m:
            return f"{m.group(1)} этап{m.group(2)}".strip()
        return st
    d1 = date.fromisoformat(ev["date_from"])
    d2 = date.fromisoformat(ev["date_to"])
    if d1 == d2:
        label = d1.strftime("%d.%m.%Y")
    elif d1.year == d2.year:
        label = f"{d1.strftime('%d.%m')}–{d2.strftime('%d.%m.%Y')}"
    else:
        label = f"{d1.strftime('%d.%m.%Y')}–{d2.strftime('%d.%m.%Y')}"
    return f"Этап {label}"


def aware_dates(ev: dict):
    d1 = date.fromisoformat(ev["date_from"])
    d2 = date.fromisoformat(ev["date_to"])
    return (
        datetime.combine(d1, time(9, 0), tzinfo=MSK),
        datetime.combine(d2, time(19, 0), tzinfo=MSK),
    )


# --- Проверки ---
assert len(EVENTS) == 44, len(EVENTS)
by_series = defaultdict(list)
for ev in EVENTS:
    by_series[ev["series"]].append(ev)

unknown = set(by_series) - set(CHAMPIONSHIPS)
assert not unknown, f"Неизвестные серии: {unknown}"
assert sum(len(v) for v in by_series.values()) == 44

parent = SeasonArchivePage.objects.get(id=60)
print("Родитель:", parent.id, parent.title, parent.url_path, "live=", parent.live)

# Проверяем классы
all_class_names = {name for cfg in CHAMPIONSHIPS.values() for _, name in cfg["classes"]}
rc_by_name = {rc.name: rc for rc in RaceClass.objects.filter(name__in=all_class_names)}
missing_classes = sorted(all_class_names - set(rc_by_name))
assert not missing_classes, f"Нет классов в БД: {missing_classes}"
print("Классы найдены:", len(rc_by_name))

# Проверяем трассы
track_ids = {match_track_id(ev.get("location", ""), ev.get("region", "")) for ev in EVENTS}
track_ids.discard(None)
existing_track_ids = set(Page.objects.none().values_list("id", flat=True))  # placeholder
from website.models import Track
existing_track_ids = set(Track.objects.filter(id__in=track_ids).values_list("id", flat=True))
assert track_ids <= existing_track_ids, f"Нет трасс: {track_ids - existing_track_ids}"
print("Трассы найдены:", sorted(existing_track_ids))

# Проверяем, нет ли уже таких чемпионатов под родителем
existing_titles = set(parent.get_children().values_list("title", flat=True))
conflicts = sorted({cfg["title"] for cfg in CHAMPIONSHIPS.values()} & existing_titles)
assert not conflicts, f"Уже есть страницы с такими названиями: {conflicts}"

# План
plan = []
for series, evs in by_series.items():
    cfg = CHAMPIONSHIPS[series]
    evs_sorted = sorted(evs, key=lambda e: (e["date_from"], e["date_to"], e["id"]))
    plan.append((evs_sorted[0]["date_from"], cfg["title"], series, evs_sorted, cfg["classes"]))
plan.sort(key=lambda x: (x[0], x[1]))

total_events = 0
print("\nПЛАН ИМПОРТА (черновики):")
for _, title, series, evs, classes in plan:
    n = len(evs) * len(classes)
    total_events += n
    print(f"- {title}: этапов {len(evs)}, классов {len(classes)}, EventPage {n}")
    for ev in evs:
        tid = match_track_id(ev.get("location", ""), ev.get("region", ""))
        print(f"    {ev['id']} {ev['date_from']}..{ev['date_to']} | {stage_title(ev)!r} | track={tid} | {len(classes)} классов")
print(f"ИТОГО: чемпионатов {len(plan)}, этапов {len(EVENTS)}, EventPage {total_events}")

if not APPLY:
    print("\nDRY-RUN: ничего не создано (запустите с APPLY=1 для создания черновиков).")
else:
    existing_slugs = set(Page.objects.values_list("slug", flat=True))
    def make_slug(title: str) -> str:
        base = slugify(unidecode(title))[:70].strip("-") or "page"
        slug = base
        i = 2
        while slug in existing_slugs:
            slug = f"{base}-{i}"
            i += 1
        existing_slugs.add(slug)
        return slug

    created = {"championships": 0, "stages": 0, "events": 0, "occurrences": 0, "groups": 0}
    with transaction.atomic():
        for _, title, series, evs, classes in plan:
            cp = ChampionshipPage(
                title=title,
                slug=make_slug(title),
                is_completed=False,
                live=False,
            )
            parent.add_child(instance=cp)
            cp.save_revision()
            created["championships"] += 1

            for ev in evs:
                st_title = stage_title(ev)
                start_dt, end_dt = aware_dates(ev)
                track = Track.objects.filter(id=match_track_id(ev.get("location", ""), ev.get("region", ""))).first()
                sp = StagePage(
                    title=st_title,
                    slug=make_slug(f"{title} {st_title} {ev['date_from']}"),
                    start_date=start_dt,
                    end_date=end_dt,
                    track=track,
                    live=False,
                )
                cp.add_child(instance=sp)
                sp.save_revision()
                created["stages"] += 1

                for label, rc_name in classes:
                    ep = EventPage(
                        title=st_title,
                        admin_title=f"{st_title} - {label}",
                        slug=make_slug(f"{title} {st_title} {label} {ev['date_from']}"),
                        track=track,
                        live=False,
                    )
                    sp.add_child(instance=ep)
                    ep.save_revision()
                    created["events"] += 1
                    EventOccurrence.objects.create(event=ep, start=start_dt, end=end_dt)
                    created["occurrences"] += 1
                    RaceClassResultGroup.objects.create(page=ep, race_class=rc_by_name[rc_name])
                    created["groups"] += 1

    print("\nСОЗДАНО:", created)
    print("Все страницы созданы с live=False (черновики).")

    # Проверка
    created_champs = ChampionshipPage.objects.filter(id__gte=0, title__in=[cfg["title"] for cfg in CHAMPIONSHIPS.values()], live=False)
    print("Проверка черновиков ChampionshipPage:", created_champs.count())
    print("Их StagePage:", sum(StagePage.objects.child_of(c).count() for c in created_champs))
    print("Их EventPage:", sum(EventPage.objects.child_of(sp).count() for c in created_champs for sp in StagePage.objects.child_of(c)))
    print("Опубликованных среди них:", sum(1 for c in created_champs if c.live))
