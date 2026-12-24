#!/usr/bin/env python3
"""Итоговая сборка календаря по картингу на 2027 год по обновлённому файлу пользователя.

Источники:
- data/calendar-2027-user-base.csv — 36 строк из обновлённого пользователем Excel
  (зимние ледовые этапы удалены пользователем);
- афиша «Картинг регионов. 2 глава, год 2027» (8 событий; VK/Telegram проекта).

Правила:
- столбец «Этап» заполняется для всех строк из «Название» / «Серия»;
- из «Название» и «Серия» удаляются названия этапов и «зимний картинг»;
- fkrussia.com не используется;
- для событий без номера этапа в столбце «Этап» ставится «—».

Запуск:
    python3 karting_calendar/finalize_calendar_2027.py
"""

from __future__ import annotations

import csv
import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
BASE_CSV = DATA / "calendar-2027-user-base.csv"

OUT_JSON = DATA / "calendar-2027.json"
OUT_CSV = DATA / "calendar-2027.csv"
OUT_XLSX = DATA / "calendar-2027.xlsx"
OUT_MD = ROOT / "calendar-2027.md"

HEADERS_RU = [
    "№", "Дата начала", "Дата окончания", "Название", "Серия", "Этап",
    "Уровень", "Регион", "Место проведения", "Широта", "Долгота",
    "Статус", "Источник", "Ссылка", "Примечания / расхождения", "Проверить",
]


def clean(s: Any) -> str:
    return " ".join(str(s or "").replace("\xa0", " ").split())


def parse_float(v: Any) -> float | None:
    s = clean(v).replace(",", ".")
    if not s:
        return None
    try:
        return float(s)
    except ValueError:
        return None


def remove_fkrussia(text: str) -> str:
    """Убирает из примечаний фрагменты про fkrussia.com."""
    if "fkrussia" not in text.lower():
        return text
    parts = [p.strip() for p in text.split("|")]
    kept = []
    for part in parts:
        if "fkrussia" in part.lower():
            # В части может быть общее примечание и фрагмент про fkrussia через ";".
            clauses = [c.strip() for c in part.split(";")]
            clauses = [c for c in clauses if "fkrussia" not in c.lower()]
            if clauses:
                kept.append("; ".join(clauses))
        else:
            kept.append(part)
    out = " | ".join(kept).strip()
    if out and not out.endswith((".", ")", "»")):
        out += "."
    return out


def normalize_row(r: dict[str, str]) -> dict[str, Any]:
    title = clean(r.get("Название"))
    series = clean(r.get("Серия"))
    stage = clean(r.get("Этап"))
    tl = title.lower()

    # 1. Чемпионат и Первенство России (Н)
    if "чемпионат" in tl and "первенств" in tl and "россии" in tl and "(н)" in tl:
        m = re.search(r"-\s*(\d+)\s+этап\s*(заключительный)?\s*$", title, flags=re.I)
        if m:
            stage = f"{m.group(1)}-й этап" + (" (заключительный)" if m.group(2) else "")
        name = "Чемпионат и Первенство России (Н)"
        title = series = name

    # 2. Чемпионат и Первенство России
    elif "чемпионат" in tl and "первенств" in tl and "россии" in tl:
        m = re.match(r"^(\d+)-й\s+этап\s*(заключительный)?\s+(.*)$", title, flags=re.I)
        if m:
            stage = f"{m.group(1)}-й этап" + (" (заключительный)" if m.group(2) else "")
        elif "заключительный" in tl:
            m2 = re.search(r"(\d+)-й\s+этап", title, flags=re.I)
            if m2:
                stage = f"{m2.group(1)}-й этап (заключительный)"
        name = "Чемпионат и Первенство России"
        title = series = name

    # 3. Всероссийские соревнования, включая «Зимний Кубок - N»
    elif "всероссийские соревнования" in tl:
        if "зимний кубок" in tl:
            m = re.search(r"Зимний Кубок\s*-\s*(\d+)", title, flags=re.I)
            if m:
                stage = f"Зимний Кубок - {m.group(1)}"
        else:
            m = re.search(r"\((\d+)\)", title)
            if m:
                stage = f"{m.group(1)}-й этап"
        name = "Всероссийские соревнования"
        title = series = name

    # 4. Серия Ротакс Макс
    elif "ротакс" in tl:
        m = re.match(r"^(\d+)-й\s+этап\b", title, flags=re.I)
        if m:
            stage = f"{m.group(1)}-й этап"
        name = "Серия Ротакс Макс"
        title = series = name

    # 5. Межрегиональные соревнования
    elif "межрегиональные соревнования" in tl:
        title = series = "Межрегиональные соревнования"
        if not stage:
            stage = "—"

    # 6. Кубок России
    elif "кубок россии" in tl:
        title = series = "Кубок России"
        if not stage:
            stage = "—"

    # 7. Окружные чемпионаты и первенства, региональные события
    elif "федерального округа" in tl or "федеральных округов" in tl or "алтайского края" in tl:
        if not stage:
            stage = "—"
    else:
        if not stage:
            stage = "—"

    # На всякий случай убираем «зимний картинг» и явные названия этапов из Названия/Серии.
    def strip_extra(s: str) -> str:
        s = re.sub(r"\s*[—,-]?\s*\bзимний картинг\b.*$", "", s, flags=re.I).strip()
        s = re.sub(r"^\d+-й\s+этап\s+", "", s, flags=re.I).strip()
        s = re.sub(r"\s*[-—]\s*\d+\s+этап(\s+заключительный)?\s*$", "", s, flags=re.I).strip()
        s = re.sub(r"\s*\(\d+\)\s*$", "", s).strip()
        return s

    title = strip_extra(title)
    series = strip_extra(series)
    if not stage:
        stage = "—"

    notes = remove_fkrussia(clean(r.get("Примечания / расхождения")))

    return {
        "id": clean(r["№"]),
        "date_from": clean(r["Дата начала"]),
        "date_to": clean(r["Дата окончания"]),
        "title": title,
        "series": series,
        "stage": stage,
        "discipline": "Картинг",
        "level": clean(r.get("Уровень")) or "federal",
        "region": clean(r.get("Регион")),
        "location": clean(r.get("Место проведения")),
        "lat": parse_float(r.get("Широта")),
        "lon": parse_float(r.get("Долгота")),
        "status": clean(r.get("Статус")) or "planned",
        "source": clean(r.get("Источник")),
        "source_url": clean(r.get("Ссылка")),
        "notes": [notes] if notes else [],
        "discrepancies": [],
        "needs_verification": clean(r.get("Проверить")).lower() in ("да", "yes", "true", "1"),
    }


def karting_regions_events() -> list[dict[str, Any]]:
    """8 событий «Картинг регионов. 2 глава, 2027» по официальной афише проекта."""
    source = "Картинг регионов — официальное сообщество проекта (VK/Telegram)"
    url = "https://vk.ru/kartingregionclub"
    rows = [
        ("2027-046", "2027-04-23", "2027-04-25", "1-й этап", "Ростовская область", "г. Ростов-на-Дону, картодром «Лемар»", 47.10882646, 39.65559245),
        ("2027-047", "2027-05-21", "2027-05-23", "2-й этап", "Курская область", "г. Курск, СЦ «Картинг»", None, None),
        ("2027-048", "2027-06-11", "2027-06-13", "3-й этап", "Рязанская область", "г. Рязань, картодром «Атрон»", 54.58864218, 39.62005724),
        ("2027-049", "2027-07-02", "2027-07-04", "4-й этап", "Москва", "г. Зеленоград, картодром «Талисман»", None, None),
        ("2027-050", "2027-07-23", "2027-07-25", "5-й этап", "Владимирская область", "г. Ковров, СЦ «Мотодром Арена»", None, None),
        ("2027-051", "2027-08-06", "2027-08-08", "6-й этап", "Курская область", "г. Курск, СЦ «Картинг»", None, None),
        ("2027-052", "2027-09-03", "2027-09-05", "7-й этап", "Санкт-Петербург", "г. Санкт-Петербург", None, None),
        ("2027-053", "2027-10-08", "2027-10-10", "Гранд Финал", "Рязанская область", "г. Рязань, картодром «Атрон»", 54.58864218, 39.62005724),
    ]
    result = []
    for rid, d_from, d_to, stage, region, place, lat, lon in rows:
        result.append(
            {
                "id": rid,
                "date_from": d_from,
                "date_to": d_to,
                "title": "Картинг регионов",
                "series": "Картинг регионов",
                "stage": stage,
                "discipline": "Картинг",
                "level": "regional",
                "region": region,
                "location": place,
                "lat": lat,
                "lon": lon,
                "status": "planned",
                "source": source,
                "source_url": url,
                "notes": ["2 глава 2027"],
                "discrepancies": [],
                "needs_verification": False,
            }
        )
    return result


def write_json(events: list[dict[str, Any]], meta: dict[str, Any]) -> None:
    payload = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "year": 2027,
        "source_file": "calendar-2027.xlsx (обновлённый файл пользователя) + афиша «Картинг регионов. 2 глава, 2027»",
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
    ws.append(HEADERS_RU)

    header_fill = PatternFill("solid", fgColor="1F4E78")
    header_font = Font(color="FFFFFF", bold=True)
    thin = Side(style="thin", color="D9D9D9")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    for c in range(1, len(HEADERS_RU) + 1):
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
        for c in range(1, len(HEADERS_RU) + 1):
            cell = ws.cell(row=r_idx, column=c)
            cell.border = border
            cell.alignment = Alignment(vertical="top", wrap_text=(c in (4, 5, 6, 9, 13, 14, 15)))
            if e.get("discrepancies"):
                cell.fill = disc_fill
            elif e.get("needs_verification"):
                cell.fill = warn_fill

    widths = [9, 12, 12, 34, 30, 22, 10, 22, 38, 11, 11, 11, 38, 30, 60, 10]
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions

    ws2 = wb.create_sheet("Пояснения")
    lines = [
        ["Сводный календарь по картингу на 2027 год", ""],
        ["Сформировано", datetime.now().strftime("%d.%m.%Y %H:%M")],
        ["Базовый источник", "Обновлённый файл calendar-2027.xlsx (36 строк; зимние ледовые этапы удалены пользователем); сверка — raf.su/discipline/karting и сайты федераций/организаторов"],
        ["Строк в обновлённом файле", meta["base_rows"]],
        ["Добавлено событий «Картинг регионов»", meta["karting_regions_added"]],
        ["Всего событий", meta["total"]],
        ["Заполнение столбца «Этап»", "Столбец «Этап» заполнен для всех строк: номер этапа взят из «Название» / «Серия», для событий без номера этапа указано «—»."],
        ["Очистка «Название» и «Серия»", "Из столбцов «Название» и «Серия» удалены названия этапов и упоминания «зимний картинг»; название серии/соревнования приведено к единому виду."],
        ["Дубли", "В файле пользователя объединены дублирующие строки 16 и 17 (02–04.07.2027, Рязань, «СЕРИЯ РОТАКС МАКС» и «4-й этап СЕРИЯ РОТАКС МАКС») — оставлена одна запись 2027-025."],
        ["Расхождение 1", "1-й этап ЧиП России: РАФ — 25–28.03.2027 (Сочи/Пластунка); SMP Karting — 25–27.03.2027."],
        ["Расхождение 2", "7-й этап ЧиП России: РАФ — 23–26.09.2027, пгт. Богатые Сабы («Аргамак»); SMP Karting — 23–26.09.2027, Алексеевское."],
        ["Картинг регионов", "Добавлены 8 событий 2 главы 2027 по официальной афише проекта (VK vk.ru/kartingregionclub, Telegram t.me/kartingregionov): 23–25.04 Ростов-на-Дону (Лемар), 21–23.05 Курск (СЦ «Картинг»), 11–13.06 Рязань (Атрон), 02–04.07 Зеленоград (Талисман), 23–25.07 Ковров (Мотодром Арена), 06–08.08 Курск (СЦ «Картинг»), 03–05.09 Санкт-Петербург, 08–10.10 Гранд Финал, Рязань (Атрон)."],
        ["Не включено", "Зимние ледовые этапы (удалены пользователем); события сторонних сайтов команд не используются — ориентир на сайты федераций и организаторов; Формула 4 — не картинг; события SMP Karting вне файла РАФ (Академия РАФ, зимний этап 15–17.01.2027) в основной список не включены."],
    ]
    for line in lines:
        ws2.append(line)
    ws2.column_dimensions["A"].width = 38
    ws2.column_dimensions["B"].width = 120
    for r in range(1, len(lines) + 1):
        ws2.cell(row=r, column=2).alignment = Alignment(wrap_text=True, vertical="top")
    ws2["A1"].font = Font(bold=True, size=13)
    wb.save(OUT_XLSX)


def write_md(events: list[dict[str, Any]], meta: dict[str, Any]) -> None:
    lines = []
    lines.append("# Сводный календарь соревнований по картингу — 2027 год")
    lines.append("")
    lines.append(f"**Сформировано:** {datetime.now().strftime('%d.%m.%Y')}  ")
    lines.append("**Базовый источник:** обновлённый пользователем `calendar-2027.xlsx` (36 строк) + афиша «Картинг регионов. 2 глава, 2027».")
    lines.append("")
    lines.append(f"- Строк в обновлённом файле: **{meta['base_rows']}** (зимние ледовые этапы удалены пользователем).")
    lines.append(f"- Добавлено событий «Картинг регионов»: **{meta['karting_regions_added']}**.")
    lines.append(f"- **Всего в сводном списке: {meta['total']} событий.**")
    lines.append("")
    lines.append("## Отмеченные расхождения")
    lines.append("")
    lines.append("- **1-й этап ЧиП России** (25–28.03.2027, Сочи/Пластунка): SMP Karting указывает 25–27.03.2027.")
    lines.append("- **7-й этап ЧиП России** (23–26.09.2027, Богатые Сабы, «Аргамак»): SMP Karting указывает 23–26.09.2027, Алексеевское.")
    lines.append("- **Дубль**: строки 16–17 (02–04.07.2027, Рязань, «Серия Ротакс Макс») объединены в одну запись 2027-025.")
    lines.append("")
    lines.append("## Календарь")
    lines.append("")
    lines.append("| № | Даты | Название | Серия | Этап | Регион и место | Уровень | Примечания / расхождения |")
    lines.append("|---|---|---|---|---|---|---|---|")
    for e in events:
        dates = e["date_from"] if e["date_from"] == e["date_to"] else f"{e['date_from']} — {e['date_to']}"
        place = ", ".join(x for x in [e.get("region", ""), e.get("location", "")] if x)
        note_parts = list(e.get("discrepancies") or []) + list(e.get("notes") or [])
        note = " | ".join(note_parts).replace("|", "\\|")
        if e.get("needs_verification"):
            note = ("⚠ " + note) if note else "⚠ требует проверки"
        lines.append(
            f"| {e['id']} | {dates} | {e['title']} | {e.get('series','')} | {e.get('stage','')} | {place} | {e.get('level','')} | {note} |"
        )
    lines.append("")
    lines.append("Файлы: `data/calendar-2027.json`, `data/calendar-2027.csv`, `data/calendar-2027.xlsx`.")
    lines.append("")
    OUT_MD.write_text("\n".join(lines), encoding="utf-8")


def main() -> int:
    with BASE_CSV.open(encoding="utf-8-sig", newline="") as fh:
        raw_rows = list(csv.DictReader(fh))

    events = [normalize_row(r) for r in raw_rows]
    kr = karting_regions_events()
    events.extend(kr)
    events.sort(key=lambda e: (e["date_from"], e["date_to"], e["id"]))

    meta = {
        "base_rows": len(raw_rows),
        "karting_regions_added": len(kr),
        "total": len(events),
    }
    write_json(events, meta)
    write_csv(events)
    write_xlsx(events, meta)
    write_md(events, meta)
    print(f"Готово: {len(events)} событий (база {len(raw_rows)} + Картинг регионов {len(kr)})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
