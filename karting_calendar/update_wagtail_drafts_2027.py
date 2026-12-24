"""Переименование черновиков 2027, время 09:00–17:00 и сохранение версий с классами.

Запуск на сервере:
    APPLY=1 DJANGO_SETTINGS_MODULE=mysite.settings.prod python manage.py shell < /tmp/update_wagtail_drafts_2027.py
"""

import os
import re
from datetime import datetime, time
from zoneinfo import ZoneInfo

from django.db import transaction
from django.utils.text import slugify
from unidecode import unidecode

from wagtail.models import Page
from website.models import (
    ChampionshipPage,
    EventOccurrence,
    EventPage,
    RaceClassResultGroup,
    StagePage,
)

APPLY = os.environ.get("APPLY") == "1"
MSK = ZoneInfo("Europe/Moscow")

OUR_CHAMPIONSHIPS = [
    "Всероссийские соревнования 2027",
    "Чемпионат и Первенство России 2027",
    "Картинг регионов 2027",
    "Межрегиональные соревнования 2027",
    "Чемпионат и Первенство России (Н) 2027",
    'Первенство / Кубок РАФ "Серия Ротакс Макс" 2027',
    "Чемпионат и Первенство Алтайского края по картингу 2027",
    "Чемпионат и Первенство ЦФО 2027",
    "Чемпионат и Первенство ПФО и УФО 2027",
    "Чемпионат и Первенство СФО 2027",
    "Чемпионат и Первенство ЮФО 2027",
    "Кубок России 2027",
]

parent = Page.objects.get(id=60)
champs = list(
    ChampionshipPage.objects.child_of(parent)
    .filter(live=False, title__in=OUR_CHAMPIONSHIPS)
    .order_by("path")
)
assert len(champs) == 12, f"Найдено чемпионатов: {len(champs)}"


def new_stage_title(old_title: str, number: int) -> str:
    # Особая подпись этапа сохраняется (как в таблице).
    if old_title in ("Гранд Финал",) or old_title.startswith("Зимний Кубок - "):
        return old_title
    suffix = " (заключительный)" if "заключительный" in old_title.lower() else ""
    return f"{number} этап{suffix}"


def msk_dates(stage: StagePage):
    d1 = stage.start_date.astimezone(MSK).date()
    d2 = stage.end_date.astimezone(MSK).date()
    start = datetime.combine(d1, time(9, 0), tzinfo=MSK)
    end = datetime.combine(d2, time(17, 0), tzinfo=MSK)
    return start, end


def unique_slug_for(page, desired: str) -> str:
    base = slugify(unidecode(desired))[:80].strip("-") or "page"
    slug = base
    i = 2
    while Page.objects.filter(slug=slug).exclude(pk=page.pk).exists():
        slug = f"{base}-{i}"
        i += 1
    return slug


plan = []
for ch in champs:
    stages = list(StagePage.objects.child_of(ch).order_by("start_date", "path"))
    for i, sp in enumerate(stages, 1):
        old_title = sp.title
        ntitle = new_stage_title(old_title, i)
        evs = list(EventPage.objects.child_of(sp).order_by("path"))
        labels = []
        for ep in evs:
            old_prefix = old_title + " - "
            label = ep.admin_title[len(old_prefix):] if ep.admin_title.startswith(old_prefix) else ep.admin_title
            labels.append((ep, label))
        plan.append((ch, sp, old_title, ntitle, labels))

print("ПЛАН ПЕРЕИМЕНОВАНИЯ:")
for ch, sp, old_title, ntitle, labels in plan:
    print(f"{ch.title}: {old_title!r} -> {ntitle!r} | EventPage={len(labels)}")
    if not labels:
        print("  ВНИМАНИЕ: нет EventPage!")

# Проверка, что все EventPage имеют ровно одну группу класса
bad_groups = []
for ch, sp, old_title, ntitle, labels in plan:
    for ep, label in labels:
        groups = list(RaceClassResultGroup.objects.filter(page=ep))
        if len(groups) != 1:
            bad_groups.append((ep.id, ep.admin_title, len(groups)))
assert not bad_groups, f"Страницы с неверным числом классов: {bad_groups[:10]}"
print("Проверка классов: у всех EventPage ровно 1 класс.")

if not APPLY:
    print("DRY-RUN: изменения не применены.")
else:
    with transaction.atomic():
        for ch, sp, old_title, ntitle, labels in plan:
            start_dt, end_dt = msk_dates(sp)
            sp.title = ntitle
            sp.start_date = start_dt
            sp.end_date = end_dt
            sp.slug = unique_slug_for(sp, f"{ch.slug} {ntitle} {start_dt.date()}")
            sp.save()
            sp.save_revision()

            for ep, label in labels:
                ep.title = ntitle
                ep.admin_title = f"{ntitle} - {label}"
                ep.slug = unique_slug_for(ep, f"{ch.slug} {ntitle} {label} {start_dt.date()}")
                ep.save()
                # Даты/время в блоке Dates and times — это EventOccurrence
                occs = list(EventOccurrence.objects.filter(event=ep))
                if not occs:
                    EventOccurrence.objects.create(event=ep, start=start_dt, end=end_dt)
                else:
                    for occ in occs:
                        occ.start = start_dt
                        occ.end = end_dt
                        occ.save()
                # Сохраняем версию ПОСЛЕ заполнения occurrences и race_class_groups
                ep.save_revision()

    print("ПРИМЕНЕНО. Обновлено этапов:", len(plan))
    print("Обновлено EventPage:", sum(len(x[4]) for x in plan))

    # Проверка
    all_stages = [sp for ch in champs for sp in StagePage.objects.child_of(ch)]
    all_events = [ep for sp in all_stages for ep in EventPage.objects.child_of(sp)]
    print("Проверка: этапов", len(all_stages), "событий", len(all_events))
    print("Все этапы 09:00–17:00:",
          all(sp.start_date.astimezone(MSK).strftime("%H:%M") == "09:00" and
              sp.end_date.astimezone(MSK).strftime("%H:%M") == "17:00" for sp in all_stages))
    print("Все occurrences 09:00–17:00:",
          all(o.start.astimezone(MSK).strftime("%H:%M") == "09:00" and
              o.end.astimezone(MSK).strftime("%H:%M") == "17:00"
              for ep in all_events for o in EventOccurrence.objects.filter(event=ep)))
    # Проверка ревизий: occurrences и race_class_groups не пусты
    bad_rev = []
    for ep in all_events:
        rev = ep.latest_revision
        data = rev.content if rev else {}
        if not data.get("occurrences") or not data.get("race_class_groups"):
            bad_rev.append(ep.id)
    print("Ревизии без occurrences/классов:", len(bad_rev), bad_rev[:10])
    print("Опубликованных среди обновлённых:", sum(1 for c in champs if c.live),
          sum(1 for sp in all_stages if sp.live), sum(1 for ep in all_events if ep.live))
