#!/usr/bin/env python3
"""Сборка сводного календаря соревнований по картингу на 2027 год.

Источники:
- data/raf-2027-official.csv — выгрузка с raf.su/discipline/karting (calendar (1).xls);
- data/events.json — ранее собранные события (региональные: ФАС Свердловской области, Кузбасс);
- data/regions_found_events.json — региональные находки (Алтайский край).

Запуск:
    python3 karting_calendar/build_calendar_2027.py
"""

from __future__ import annotations

import csv
import json
import re
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
RAФ_CSV = DATA / "raf-2027-official.csv"
EVENTS_JSON = DATA / "raw_events.json"
REGIONS_JSON = DATA / "regions_found_events.json"

OUT_JSON = DATA / "calendar-2027.json"
OUT_CSV = DATA / "calendar-2027.csv"
OUT_XLSX = DATA / "calendar-2027.xlsx"
OUT_MD = ROOT / "calendar-2027.md"


def clean(s: Any) -> str:
    return " ".join(str(s or "").replace("\xa0", " ").split())


def norm(s: str) -> str:
    s = clean(s).lower().replace("ё", "е")
    return re.sub(r"[^a-zа-я0-9]+", " ", s).strip()


def parse_ru_date(s: str) -> date:
    return datetime.strptime(s.strip(), "%d.%m.%Y").date()


def iso(d: date) -> str:
    return d.isoformat()


def series_from_raf_title(title: str) -> tuple[str, str]:
    """Возвращает (серия, этап) из названия строки РАФ."""
    t = clean(title)
    tl = t.lower()

    if "чемпионат и первенство россии (н)" in tl:
        m = re.search(r"-\s*(\d+-й этап.*)$", t)
        return "Чемпионат и Первенство России (Н)", clean(m.group(1)) if m else ""
    if "чемпионат и первенство россии" in tl:
        m = re.search(r"(\d+-й этап.*)$", t)
        return "Чемпионат и Первенство России", clean(m.group(1)) if m else ""
    if "всероссийские соревнования" in tl:
        if "зимний кубок" in tl:
            m = re.search(r"Зимний Кубок\s*-\s*(\d+)", t, flags=re.I)
            return "Всероссийские соревнования «Зимний Кубок»", f"Зимний Кубок - {m.group(1)}" if m else ""
        m = re.search(r"\((\d+)\)", t)
        return "Всероссийские соревнования", f"({m.group(1)})" if m else ""
    if "ротакс макс" in tl:
        m = re.search(r"(\d+-й этап)", t)
        return "Серия Ротакс Макс", clean(m.group(1)) if m else ""
    if "кубок россии" in tl:
        return "Кубок России", ""
    if "центрального федерального округа" in tl:
        return "Чемпионат и Первенство ЦФО", ""
    if "приволжского и уральского" in tl:
        return "Чемпионат и Первенство ПФО и УФО", ""
    if "сибирского федерального округа" in tl:
        return "Чемпионат и Первенство СФО", ""
    if "южного федерального округа" in tl:
        return "Чемпионат и Первенство ЮФО", ""
    if "межрегиональные соревнования" in tl:
        return "Межрегиональные соревнования", ""
    return t, ""


def load_official() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    rows = list(csv.DictReader(RAФ_CSV.open(encoding="utf-8-sig", newline="")))
    parsed: list[dict[str, Any]] = []
    for i, r in enumerate(rows, 1):
        d_from = parse_ru_date(r["Дата начала"])
        d_to = parse_ru_date(r["Дата окончания"])
        region = clean(r.get("Регион"))
        place = clean(r.get("Место проведения"))
        lat = None
        lon = None
        try:
            lat = float(r.get("Широта")) if r.get("Широта") not in (None, "") else None
            lon = float(r.get("Долгота")) if r.get("Долгота") not in (None, "") else None
        except ValueError:
            pass
        series, stage = series_from_raf_title(r["Название"])
        parsed.append(
            {
                "row": i,
                "date_from": iso(d_from),
                "date_to": iso(d_to),
                "title": clean(r["Название"]),
                "series": series,
                "stage": stage,
                "discipline": clean(r.get("Дисциплина")) or "Картинг",
                "level": "federal",
                "region": region,
                "location": place,
                "lat": lat,
                "lon": lon,
                "status": "planned",
                "status_source": clean(r.get("Статус")) or "Предстоящее",
                "source": "РАФ — raf.su/discipline/karting (файл calendar (1).xls)",
                "source_url": "https://raf.su/discipline/karting",
                "notes": [],
                "discrepancies": [],
                "needs_verification": False,
            }
        )
    return parsed, []


def dedupe_official(events: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Убирает семантические дубли: одинаковые даты и место, где одно название
    является уточнением другого (например, «СЕРИЯ РОТАКС МАКС» и
    «4-й этап СЕРИЯ РОТАКС МАКС»). Параллельные разные соревнования
    (Кубок России и Зимний Кубок - 1) не склеиваются.
    """
    groups: dict[tuple[str, str, str], list[dict[str, Any]]] = defaultdict(list)
    for ev in events:
        groups[(ev["date_from"], ev["date_to"], ev["location"])].append(ev)

    result: list[dict[str, Any]] = []
    removed: list[dict[str, Any]] = []
    for key, items in groups.items():
        if len(items) == 1:
            result.append(items[0])
            continue
        # Ищем пары, где одно нормализованное название входит в другое.
        merged = []
        used: set[int] = set()
        for i, a in enumerate(items):
            if i in used:
                continue
            group = [a]
            na = norm(a["title"])
            for j in range(i + 1, len(items)):
                if j in used:
                    continue
                b = items[j]
                nb = norm(b["title"])
                if na in nb or nb in na:
                    group.append(b)
                    used.add(j)
            if len(group) > 1:
                # Оставляем более конкретное название (более длинное).
                group.sort(key=lambda x: len(x["title"]), reverse=True)
                keep = group[0]
                keep["notes"].append(
                    "Объединены дублирующие строки РАФ: "
                    + " / ".join(f"стр. {x['row']} «{x['title']}»" for x in sorted(group, key=lambda x: x["row"]))
                )
                keep["needs_verification"] = True
                merged.append(keep)
                for x in group[1:]:
                    removed.append(
                        {
                            "row": x["row"],
                            "title": x["title"],
                            "date_from": x["date_from"],
                            "date_to": x["date_to"],
                            "merged_into_row": keep["row"],
                            "reason": "дубль по датам и месту; название является уточнением/вариантом другого",
                        }
                    )
            else:
                merged.append(a)
            used.add(i)
        result.extend(merged)
    return result, removed


def add_discrepancy_marks(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    marks = []
    for ev in events:
        if ev["date_from"] == "2027-03-25" and "1-й этап Чемпионата и Первенства России" in ev["title"]:
            ev["discrepancies"].append(
                "1-й этап ЧиП России: РАФ — 25–28.03.2027 (Сочи/Пластунка); "
                "SMP Karting — 25–27.03.2027; fkrussia.com — 27–28.03.2027 (только гоночные дни)."
            )
            ev["notes"].append("Требуется сверка дат с организатором (РАФ/SMP Karting).")
            ev["needs_verification"] = True
            marks.append({"event": ev["title"], "dates": [ev["date_from"], ev["date_to"]], "type": "1-й этап ЧиП"})
        if ev["date_from"] == "2027-09-23" and "7-й этап Чемпионата и Первенства России" in ev["title"]:
            ev["discrepancies"].append(
                "7-й этап ЧиП России: РАФ — 23–26.09.2027, пгт. Богатые Сабы («Аргамак»); "
                "SMP Karting — 23–26.09.2027, Алексеевское; fkrussia.com — 25–26.09.2027, Алексеевское."
            )
            ev["notes"].append("Требуется сверка места и дат с организатором (РАФ/SMP Karting).")
            ev["needs_verification"] = True
            marks.append({"event": ev["title"], "dates": [ev["date_from"], ev["date_to"]], "type": "7-й этап ЧиП"})
    return marks


def load_regional_events() -> list[dict[str, Any]]:
    regional: list[dict[str, Any]] = []

    # 1) События, уже собранные в events.json за 2027 год от региональных источников.
    if EVENTS_JSON.exists():
        payload = json.loads(EVENTS_JSON.read_text(encoding="utf-8"))
        canonical = payload if isinstance(payload, list) else payload.get("events", [])
        for e in canonical:
            date_from = e.get("date_from", "")
            if not date_from.startswith("2027"):
                continue
            source_ids = {e.get("source_id")}
            if "fas_so" in source_ids:
                stage = e.get("stage") or ""
                # Нормализуем этап для заголовка.
                m = re.search(r"(\d+)\s*этап", stage)
                stage_num = m.group(1) if m else ""
                title = (
                    f"Кубок Свердловской области / Областные соревнования по зимнему картингу"
                    + (f" — {stage_num} этап" if stage_num else "")
                )
                regional.append(
                    {
                        "date_from": e["date_from"],
                        "date_to": e["date_to"],
                        "title": title,
                        "series": "Кубок Свердловской области и Областные соревнования (зимний картинг)",
                        "stage": f"{stage_num} этап" if stage_num else "",
                        "discipline": "Картинг",
                        "level": "regional",
                        "region": e.get("region") or "Свердловская область",
                        "location": e.get("location") or e.get("city") or "",
                        "lat": None,
                        "lon": None,
                        "status": "planned",
                        "status_source": "по данным ФАС Свердловской области",
                        "source": "ФАС Свердловской области (fas-so.ru)",
                        "source_url": e.get("source_url") or "https://fas-so.ru/discipliny/karting/kalendarnyj-plan-zimnih-oficialnyh-sorevnovanij-2026-2027g-g",
                        "notes": (["Классы: " + ", ".join(e.get("classes", []))] if e.get("classes") else []),
                        "discrepancies": [],
                        "needs_verification": False,
                    }
                )
            elif "kuzbass" in source_ids:
                stage = e.get("stage") or ""
                regional.append(
                    {
                        "date_from": e["date_from"],
                        "date_to": e["date_to"],
                        "title": e.get("title") or "Первенство и Чемпионат Кузбасса по картингу",
                        "series": "Первенство и Чемпионат Кузбасса по картингу (зимний сезон 2027)",
                        "stage": stage,
                        "discipline": "Картинг",
                        "level": "regional",
                        "region": e.get("region") or "Кемеровская область",
                        "location": e.get("location") or "СТК «Кузбасский автодром», г. Топки",
                        "lat": None,
                        "lon": None,
                        "status": "planned",
                        "status_source": "по данным autodrom-kuzbass.ru",
                        "source": "СТК «Кузбасский автодром» (autodrom-kuzbass.ru)",
                        "source_url": e.get("source_url") or "https://autodrom-kuzbass.ru/calendar/",
                        "notes": list(e.get("notes") or []) + [
                            "Внимание: страницы 1-го и 2-го этапов указывают одну дату 08.01.2027 — проверить дату 2-го этапа."
                        ],
                        "discrepancies": [],
                        "needs_verification": True,
                    }
                )

    # 2) Региональные находки из regions_found_events.json (Алтайский край и др.).
    if REGIONS_JSON.exists():
        payload = json.loads(REGIONS_JSON.read_text(encoding="utf-8"))
        for e in payload.get("events", []):
            if not str(e.get("date_from", "")).startswith("2027"):
                continue
            regional.append(
                {
                    "date_from": e["date_from"],
                    "date_to": e.get("date_to") or e["date_from"],
                    "title": e.get("title") or "",
                    "series": e.get("series") or e.get("title") or "",
                    "stage": e.get("stage") or "",
                    "discipline": e.get("discipline") or "Картинг",
                    "level": "regional",
                    "region": e.get("region") or "",
                    "location": e.get("location") or "",
                    "lat": e.get("lat"),
                    "lon": e.get("lon"),
                    "status": "planned",
                    "status_source": "по данным VK/ЕКП Алтайского края",
                    "source": "Федерация автомобильного спорта Алтайского края (VK/ЕКП)",
                    "source_url": e.get("source_url") or "https://vk.ru/@fasaltrkray-raspisanie-sezona-2026",
                    "notes": [e.get("notes")] if e.get("notes") else [],
                    "discrepancies": [],
                    "needs_verification": True,
                }
            )
    return regional


def write_json(events: list[dict[str, Any]], meta: dict[str, Any]) -> None:
    payload = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "year": 2027,
        "source_file": "calendar (1).xls (raf.su/discipline/karting)",
        "count": len(events),
        "meta": meta,
        "events": events,
    }
    OUT_JSON.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def write_csv(events: list[dict[str, Any]]) -> None:
    cols = [
        "id", "date_from", "date_to", "title", "series", "stage",
        "discipline", "level", "region", "location", "lat", "lon",
        "status", "source", "source_url", "notes", "discrepancies",
        "needs_verification",
    ]
    with OUT_CSV.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=cols, delimiter=";")
        w.writeheader()
        for e in events:
            row = {c: e.get(c) for c in cols}
            row["notes"] = " | ".join(e.get("notes") or [])
            row["discrepancies"] = " | ".join(e.get("discrepancies") or [])
            row["needs_verification"] = "да" if e.get("needs_verification") else ""
            w.writerow(row)


def write_xlsx(events: list[dict[str, Any]], meta: dict[str, Any]) -> None:
    wb = Workbook()
    ws = wb.active
    ws.title = "Календарь 2027"
    headers = [
        "№", "Дата начала", "Дата окончания", "Название", "Серия", "Этап",
        "Уровень", "Регион", "Место проведения", "Широта", "Долгота",
        "Статус", "Источник", "Ссылка", "Примечания / расхождения", "Проверить",
    ]
    ws.append(headers)
    header_fill = PatternFill("solid", fgColor="1F4E78")
    header_font = Font(color="FFFFFF", bold=True)
    thin = Side(style="thin", color="D9D9D9")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    for c in range(1, len(headers) + 1):
        cell = ws.cell(row=1, column=c)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = border

    warn_fill = PatternFill("solid", fgColor="FFF2CC")
    disc_fill = PatternFill("solid", fgColor="FCE4D6")
    for r_idx, e in enumerate(events, start=2):
        notes = list(e.get("notes") or []) + list(e.get("discrepancies") or [])
        row = [
            e["id"],
            e["date_from"],
            e["date_to"],
            e["title"],
            e.get("series", ""),
            e.get("stage", ""),
            e.get("level", ""),
            e.get("region", ""),
            e.get("location", ""),
            e.get("lat"),
            e.get("lon"),
            e.get("status", ""),
            e.get("source", ""),
            e.get("source_url", ""),
            " | ".join(notes),
            "да" if e.get("needs_verification") else "",
        ]
        ws.append(row)
        for c in range(1, len(headers) + 1):
            cell = ws.cell(row=r_idx, column=c)
            cell.border = border
            cell.alignment = Alignment(vertical="top", wrap_text=(c in (4, 5, 6, 9, 13, 14, 15)))
            if e.get("discrepancies"):
                cell.fill = disc_fill
            elif e.get("needs_verification"):
                cell.fill = warn_fill

    widths = [7, 12, 12, 42, 30, 20, 10, 24, 40, 11, 11, 11, 30, 34, 55, 10]
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions

    ws2 = wb.create_sheet("Пояснения")
    lines = [
        ["Сводный календарь по картингу на 2027 год", ""],
        ["Сформировано", datetime.now().strftime("%d.%m.%Y %H:%M")],
        ["Базовый источник", "Выгрузка РАФ: https://raf.su/discipline/karting (calendar (1).xls)"],
        ["Строк в файле РАФ", meta["official_rows"]],
        ["Удалено дублей", meta["duplicates_removed"]],
        ["Событий РАФ после дедупликации", meta["official_unique"]],
        ["Добавлено региональных событий", meta["regional_added"]],
        ["Всего событий", meta["total"]],
        ["", ""],
        ["Дубли", "Строки 16 и 17 файла РАФ (02–04.07.2027, Рязань, «СЕРИЯ РОТАКС МАКС» и «4-й этап СЕРИЯ РОТАКС МАКС») объединены в одну запись."],
        ["Расхождение 1", "1-й этап ЧиП России: РАФ 25–28.03.2027 (Сочи/Пластунка); SMP Karting 25–27.03.2027; fkrussia.com 27–28.03.2027."],
        ["Расхождение 2", "7-й этап ЧиП России: РАФ 23–26.09.2027, пгт. Богатые Сабы («Аргамак»); SMP Karting 23–26.09.2027, Алексеевское; fkrussia.com 25–26.09.2027, Алексеевское."],
        ["Региональные события", "Добавлены из ФАС Свердловской области (6 этапов), Кузбасса (2 этапа) и Алтайского края (1 событие). Остальные регионы на 2027 год календарь ещё не опубликовали."],
        ["Не включено в основной список", "События SMP Karting, отсутствующие в файле РАФ (Академия РАФ, Формула 4, зимний этап 15–17.01.2027), и события fkrussia.com вне файла РАФ — см. raf-2027-comparison.md; Формула 4 — не картинг."],
    ]
    for line in lines:
        ws2.append(line)
    ws2.column_dimensions["A"].width = 34
    ws2.column_dimensions["B"].width = 110
    for r in range(1, len(lines) + 1):
        ws2.cell(row=r, column=2).alignment = Alignment(wrap_text=True, vertical="top")
    ws2["A1"].font = Font(bold=True, size=13)

    wb.save(OUT_XLSX)


def write_md(events: list[dict[str, Any]], meta: dict[str, Any]) -> None:
    lines = []
    lines.append("# Сводный календарь соревнований по картингу — 2027 год")
    lines.append("")
    lines.append(f"**Сформировано:** {datetime.now().strftime('%d.%m.%Y')}  ")
    lines.append("**Базовый источник:** выгрузка РАФ `raf.su/discipline/karting` (`calendar (1).xls`).")
    lines.append("")
    lines.append(
        f"- Строк в файле РАФ: **{meta['official_rows']}**; удалено дублей: **{meta['duplicates_removed']}**; "
        f"событий РАФ: **{meta['official_unique']}**."
    )
    lines.append(f"- Добавлено региональных событий: **{meta['regional_added']}**.")
    lines.append(f"- **Всего в сводном списке: {meta['total']} событий.**")
    lines.append("")
    lines.append("## Отмеченные расхождения")
    lines.append("")
    lines.append("- **1-й этап ЧиП России** (25–28.03.2027, Сочи/Пластунка): SMP Karting указывает 25–27.03.2027; fkrussia.com — 27–28.03.2027.")
    lines.append("- **7-й этап ЧиП России** (23–26.09.2027, Богатые Сабы, «Аргамак»): SMP Karting указывает даты 23–26.09.2027, но место Алексеевское; fkrussia.com — 25–26.09.2027, Алексеевское.")
    lines.append("- **Дубль РАФ**: строки 16–17 (02–04.07.2027, Рязань, «Серия Ротакс Макс») объединены в одну запись.")
    lines.append("")
    lines.append("## Календарь")
    lines.append("")
    lines.append("| № | Даты | Название | Серия / этап | Регион и место | Уровень | Примечания / расхождения |")
    lines.append("|---|---|---|---|---|---|---|")
    for e in events:
        dates = e["date_from"] if e["date_from"] == e["date_to"] else f"{e['date_from']} — {e['date_to']}"
        series = " / ".join(x for x in [e.get("series", ""), e.get("stage", "")] if x)
        place = ", ".join(x for x in [e.get("region", ""), e.get("location", "")] if x)
        note_parts = list(e.get("discrepancies") or []) + list(e.get("notes") or [])
        note = " | ".join(note_parts).replace("|", "\\|")
        if e.get("needs_verification") and not e.get("discrepancies"):
            note = ("⚠ " + note) if note else "⚠ требует проверки"
        if e.get("discrepancies"):
            note = "⚠ " + note
        lines.append(
            f"| {e['id']} | {dates} | {e['title']} | {series} | {place} | {e.get('level','')} | {note} |"
        )
    lines.append("")
    lines.append("Файлы: `data/calendar-2027.json`, `data/calendar-2027.csv`, `data/calendar-2027.xlsx`.")
    lines.append("")
    OUT_MD.write_text("\n".join(lines), encoding="utf-8")


def main() -> int:
    official_raw, _ = load_official()
    official, removed = dedupe_official(official_raw)
    marks = add_discrepancy_marks(official)
    regional = load_regional_events()

    events = official + regional
    events.sort(key=lambda e: (e["date_from"], e["date_to"], 0 if e["level"] == "federal" else 1, e["title"]))
    for i, e in enumerate(events, 1):
        e["id"] = f"2027-{i:03d}"

    meta = {
        "official_rows": len(official_raw),
        "duplicates_removed": len(removed),
        "official_unique": len(official),
        "regional_added": len(regional),
        "total": len(events),
        "duplicates_removed_detail": removed,
        "discrepancy_marks": marks,
    }
    write_json(events, meta)
    write_csv(events)
    write_xlsx(events, meta)
    write_md(events, meta)
    print(f"Готово: {len(events)} событий (РАФ {len(official)} + региональные {len(regional)}), дублей удалено {len(removed)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
