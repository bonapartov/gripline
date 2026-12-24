#!/usr/bin/env python3
"""Сбор официального календаря соревнований по картингу для gripline.ru.

Запуск:
    python3 karting_calendar/collect.py

Скрипт скачивает сырые снимки приоритетных источников в snapshots/,
сохраняет SQLite-базу и выгружает data/events.json, data/events.csv,
data/events.ics и отчёт report.md. Только stdlib + requests + beautifulsoup4.
"""

from __future__ import annotations

import csv
import difflib
import gzip
import hashlib
import html as html_lib
import json
import re
import sqlite3
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import requests
from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parent
SNAPSHOT_DIR = ROOT / "snapshots"
DATA_DIR = ROOT / "data"
REPORT_PATH = ROOT / "report.md"

UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)
BASE_HEADERS = {
    "User-Agent": UA,
    "Accept": "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8",
    "Accept-Language": "ru-RU,ru;q=0.9,en;q=0.5",
}

NOW = datetime.now()
TODAY = NOW.date()

RU_MONTHS = {
    "января": 1,
    "февраля": 2,
    "марта": 3,
    "апреля": 4,
    "мая": 5,
    "июня": 6,
    "июля": 7,
    "августа": 8,
    "сентября": 9,
    "октября": 10,
    "ноября": 11,
    "декабря": 12,
}
RU_MONTHS_NOM = {
    "январь": 1,
    "февраль": 2,
    "март": 3,
    "апрель": 4,
    "май": 5,
    "июнь": 6,
    "июль": 7,
    "август": 8,
    "сентябрь": 9,
    "октябрь": 10,
    "ноябрь": 11,
    "декабрь": 12,
}

SOURCES: dict[str, dict[str, Any]] = {
    "raf_su": {
        "name": "Ассоциация картинга РАФ (raf.su)",
        "url": "https://raf.su/calendars",
        "type": "HTML + JSON в :initial-challenges",
        "priority": 10,
        "attribution": "Ассоциация Картинга РАФ, raf.su",
        "robots_note": "robots.txt запрещает /admin, /cabinet, /ajax/, /search; используется только HTML /calendars?page=N.",
    },
    "smpkarting": {
        "name": "SMP Karting (smpkarting.ru)",
        "url": "https://smpkarting.ru/calendar",
        "type": "HTML-карточки",
        "priority": 20,
        "attribution": "SMP Karting, smpkarting.ru",
        "robots_note": "robots.txt запрещает только /admin/.",
    },
    "fkrussia": {
        "name": "ФКР / fkrussia.com",
        "url": "https://fkrussia.com/kalendar",
        "type": "WordPress REST (/wp-json/wp/v2/pages/17)",
        "priority": 25,
        "attribution": "fkrussia.com",
        "robots_note": "robots.txt: Disallow пусто.",
    },
    "photokarting": {
        "name": "Photokarting.ru",
        "url": "https://photokarting.ru/all-events",
        "type": "WordPress REST (pages?slug=all-events)",
        "priority": 40,
        "attribution": "photokarting.ru",
        "robots_note": "robots.txt разрешает всё, кроме wp-admin и woocommerce.",
    },
    "fasm": {
        "name": "ФАСМ — Москва (fasm.su)",
        "url": "https://fasm.su/calendar2026/",
        "type": "HTML-таблица ЕКП",
        "priority": 30,
        "attribution": "ФАСМ, fasm.su",
        "robots_note": "robots.txt: /wp-admin/ only.",
    },
    "fas_so": {
        "name": "ФАС Свердловской области (fas-so.ru)",
        "url": "https://fas-so.ru/discipliny/karting/kalendarnyj-plan-zimnih-oficialnyh-sorevnovanij-2026-2027g-g",
        "type": "HTML-таблица",
        "priority": 30,
        "attribution": "ФАС Свердловской области, fas-so.ru",
        "robots_note": "robots.txt всё разрешает.",
    },
    "rafkhv": {
        "name": "РОО «ФАС ХК» / rafkhv.ru (Google Sheets «КАРТИНГ 2026»)",
        "url": "https://rafkhv.ru/",
        "type": "Google Sheets CSV (gid=2007446987)",
        "priority": 30,
        "attribution": "РОО «ФАС ХК», rafkhv.ru",
        "robots_note": "robots.txt: Disallow /wp-admin/; используется публичный экспорт таблицы.",
    },
    "72sport": {
        "name": "72sport.org (Тюменская область)",
        "url": "https://72sport.org/calendar/",
        "type": "HTML-карточки",
        "priority": 30,
        "attribution": "72sport.org",
        "robots_note": "PDF положений в /doc/ закрыты в robots.txt; используется HTML-карточка.",
    },
    "kuzbass": {
        "name": "Кузбасский автодром (autodrom-kuzbass.ru)",
        "url": "https://autodrom-kuzbass.ru/calendar/",
        "type": "HTML-карточки и страницы событий",
        "priority": 30,
        "attribution": "СТК «Кузбасский автодром», autodrom-kuzbass.ru",
        "robots_note": "Публичные HTML-страницы календаря и событий.",
    },
    "front_wd": {
        "name": "ФАС Ростовской области (front-wd.ru)",
        "url": "https://front-wd.ru/karting.html",
        "type": "HTML (windows-1251)",
        "priority": 30,
        "attribution": "front-wd.ru",
        "robots_note": "robots.txt: 404 (ограничений нет).",
    },
    "sochi": {
        "name": "Картодром «Пластунка» / kartingsochi.ru",
        "url": "https://kartingsochi.ru/calendarmeropriytiy",
        "type": "HTML-список",
        "priority": 30,
        "attribution": "kartingsochi.ru",
        "robots_note": "robots.txt: Allow: /.",
    },
    "famsrt": {
        "name": "ФАМС Республики Татарстан (famsrt.ru)",
        "url": "https://famsrt.ru/karting/",
        "type": "HTML-таблица",
        "priority": 30,
        "attribution": "ФАМС РТ, https://famsrt.ru (обязательна активная ссылка на первоисточник)",
        "robots_note": "robots.txt: /wp-admin/ only; запрос с cookie beget=begetok.",
    },
    "prosport11": {
        "name": "Спортивный портал Республики Коми (prosport11.ru)",
        "url": "https://prosport11.ru/calendar/2739",
        "type": "HTML-карточка события",
        "priority": 40,
        "attribution": "prosport11.ru",
        "robots_note": "Публичная HTML-страница.",
    },
    "fasmo": {
        "name": "ФАС Московской области (fasmo.su)",
        "url": "https://fasmo.su/karting",
        "type": "HTML",
        "priority": 30,
        "attribution": "ФАСМО, fasmo.su",
        "robots_note": "Проверка заглушки календаря.",
    },
}

FKRUSSIA_KARTING_CATEGORIES = {
    "ЧР и ПР, Кубок России (картинг)",
    "Серия Rotax (картинг)",
    "Область, край (картинг)",
    "Всероссийские соревнования, разгоны, тесты",
}


# ---------------------------------------------------------------------------
# Утилиты
# ---------------------------------------------------------------------------


def log(message: str) -> None:
    print(f"[{datetime.now().strftime('%H:%M:%S')}] {message}", flush=True)


def clean_spaces(text: str) -> str:
    return " ".join((text or "").replace("\xa0", " ").split())


def normalize_key(text: str) -> str:
    text = (text or "").lower().replace("ё", "е")
    text = re.sub(r"[^a-zа-я0-9]+", " ", text)
    return clean_spaces(text)


def ru_month(word: str, *, nominative: bool = False) -> int | None:
    w = clean_spaces(word).strip(". ").lower()
    table = RU_MONTHS_NOM if nominative else RU_MONTHS
    if w in table:
        return table[w]
    # На случай именительного падежа без явного флага.
    return RU_MONTHS_NOM.get(w)


def short_hash(*parts: Any, length: int = 16) -> str:
    raw = "|".join(str(p or "") for p in parts)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:length]


def iso(d: date | None) -> str:
    return d.isoformat() if d else ""


def make_event(**kwargs: Any) -> dict[str, Any]:
    ev: dict[str, Any] = {
        "source_id": kwargs.pop("source_id"),
        "external_key": kwargs.pop("external_key"),
        "title": "",
        "series": "",
        "discipline": "Картинг",
        "date_from": "",
        "date_to": "",
        "city": "",
        "region": "",
        "track": "",
        "location": "",
        "classes": [],
        "organizer": "",
        "status": "planned",
        "stage": "",
        "event_type": "competition",
        "is_official": True,
        "source_url": "",
        "notes": [],
        "attachments": [],
    }
    ev.update(kwargs)
    ev["title"] = clean_spaces(ev.get("title", ""))
    ev["location"] = clean_spaces(ev.get("location", ""))
    ev["city"] = clean_spaces(ev.get("city", ""))
    ev["region"] = clean_spaces(ev.get("region", ""))
    ev["track"] = clean_spaces(ev.get("track", ""))
    ev["series"] = clean_spaces(ev.get("series", ""))
    ev["stage"] = clean_spaces(ev.get("stage", ""))
    ev["organizer"] = clean_spaces(ev.get("organizer", ""))
    return ev


def parse_day_range_dotted(text: str) -> tuple[date, date] | None:
    """Формат «24-25.01.2026», «09-11.01.2026», «01.05.2026»."""
    s = clean_spaces(text)
    m = re.fullmatch(r"(\d{1,2})\s*[-–]\s*(\d{1,2})\.(\d{1,2})\.(\d{4})", s)
    if m:
        d1, d2, month, year = (int(x) for x in m.groups())
        return date(year, month, d1), date(year, month, d2)
    m = re.fullmatch(r"(\d{1,2})\.(\d{1,2})\.(\d{4})", s)
    if m:
        d1, month, year = (int(x) for x in m.groups())
        return date(year, month, d1), date(year, month, d1)
    return None


def parse_day_month_year(text: str) -> date | None:
    s = clean_spaces(text)
    m = re.search(r"(\d{1,2})\.(\d{1,2})\.(\d{4})", s)
    if not m:
        return None
    try:
        return date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
    except ValueError:
        return None


def parse_ru_day_month_year(text: str, default_year: int | None = None) -> date | None:
    """«08 января 2027», «23 августа» (год из default_year)."""
    s = clean_spaces(text)
    m = re.search(
        r"(\d{1,2})\s+(января|февраля|марта|апреля|мая|июня|июля|августа|сентября|октября|ноября|декабря)(?:\s+(\d{4}))?",
        s.lower(),
    )
    if not m:
        return None
    year = int(m.group(3)) if m.group(3) else default_year
    if not year:
        return None
    try:
        return date(year, RU_MONTHS[m.group(2)], int(m.group(1)))
    except ValueError:
        return None


def infer_year_for_event(day: int, month: int, ended: bool) -> date:
    """SMP не указывает год у дат. У завершённых — прошлый/текущий,
    у будущих — ближайшая дата в будущем."""
    year = TODAY.year
    def _d(y: int) -> date:
        try:
            return date(y, month, day)
        except ValueError:
            return date(y, month, 28)
    d = _d(year)
    if ended:
        while d > TODAY:
            year -= 1
            d = _d(year)
    else:
        while d < TODAY:
            year += 1
            d = _d(year)
    return d


def infer_region_city(location: str) -> tuple[str, str]:
    """Аккуратно вытаскивает регион/город из строки места, не выдумывая."""
    location = clean_spaces(location)
    region = ""
    city = ""
    if not location:
        return region, city
    m = re.search(r"\bг\.\s*([^,;]+)", location)
    if m:
        city = clean_spaces(m.group(1))
    else:
        m = re.search(r"\bпгт\.\s*([^,;]+)", location)
        if m:
            city = clean_spaces(m.group(1))
        else:
            m = re.search(r"\bп\.\s*([^,;]+)", location)
            if m:
                city = clean_spaces(m.group(1))
            else:
                m = re.search(r"\bс\.\s*([^,;]+)", location)
                if m:
                    city = clean_spaces(m.group(1))

    first = clean_spaces(location.split(",")[0])
    low = first.lower()
    if low in {"мо", "московская обл."} or "московская" in low:
        region = "Московская область"
    elif any(w in low for w in ("край", "область", "республика", "округ")) and len(first) > 3:
        region = first
    elif "москва" in location.lower() and "московская" not in location.lower():
        region = "Москва"
    return region, city


class Collector:
    def __init__(self) -> None:
        self.session = requests.Session()
        self.session.headers.update(BASE_HEADERS)
        self.snapshots: list[dict[str, Any]] = []

    def fetch(
        self,
        source_id: str,
        url: str,
        *,
        ext: str = "html",
        gz: bool = False,
        headers: dict[str, str] | None = None,
        timeout: int = 90,
        retries: int = 3,
    ) -> bytes:
        last_error: Exception | None = None
        data: bytes | None = None
        content_type = ""
        for attempt in range(1, retries + 1):
            try:
                resp = self.session.get(url, headers=headers or {}, timeout=timeout)
                resp.raise_for_status()
                data = resp.content
                content_type = (resp.headers.get("Content-Type") or "").split(";")[0].strip()
                break
            except Exception as exc:  # noqa: BLE001
                last_error = exc
                if attempt < retries:
                    time.sleep(0.7 * attempt)
        if data is None:
            raise RuntimeError(f"Не удалось скачать {url}: {last_error}")
        self._save_snapshot(source_id, url, data, content_type, ext, gz)
        return data

    def _save_snapshot(
        self,
        source_id: str,
        url: str,
        data: bytes,
        content_type: str,
        ext: str,
        gz: bool,
    ) -> None:
        ts = NOW.strftime("%Y%m%dT%H%M%S")
        sha = hashlib.sha256(data).hexdigest()
        subdir = SNAPSHOT_DIR / source_id
        subdir.mkdir(parents=True, exist_ok=True)
        name = f"{ts}_{sha[:10]}.{ext}"
        if gz:
            path = subdir / f"{name}.gz"
            with gzip.open(path, "wb") as fh:
                fh.write(data)
        else:
            path = subdir / name
            path.write_bytes(data)
        try:
            rel_path = str(path.relative_to(ROOT))
        except ValueError:
            rel_path = str(path)
        self.snapshots.append(
            {
                "source_id": source_id,
                "url": url,
                "sha256": sha,
                "content_type": content_type or "application/octet-stream",
                "path": rel_path,
                "bytes": path.stat().st_size,
                "original_bytes": len(data),
                "gz": gz,
                "fetched_at": NOW.isoformat(timespec="seconds"),
            }
        )

    def text(
        self,
        source_id: str,
        url: str,
        *,
        ext: str = "html",
        gz: bool = False,
        encoding: str | None = None,
        headers: dict[str, str] | None = None,
        timeout: int = 90,
    ) -> str:
        data = self.fetch(source_id, url, ext=ext, gz=gz, headers=headers, timeout=timeout)
        if encoding:
            return data.decode(encoding, errors="replace")
        try:
            return data.decode("utf-8")
        except UnicodeDecodeError:
            return data.decode("cp1251", errors="replace")


# ---------------------------------------------------------------------------
# Источники
# ---------------------------------------------------------------------------


def parse_raf(c: Collector) -> tuple[list[dict[str, Any]], list[str]]:
    events: list[dict[str, Any]] = []
    warnings: list[str] = []
    page = 1
    last_page = 1
    while page <= last_page and page <= 50:
        url = f"https://raf.su/calendars?page={page}"
        raw = c.fetch("raf_su", url, ext="html", gz=True, timeout=120)
        text = raw.decode("utf-8", errors="replace")
        m = re.search(r':initial-challenges="([^"]+)"', text)
        if not m:
            raise RuntimeError(f"raf.su: :initial-challenges не найден на странице {page}")
        payload = json.loads(html_lib.unescape(m.group(1)))
        if page == 1:
            last_page = int(payload.get("last_page") or 1)
        data = payload.get("data") or []
        items = list(data.values()) if isinstance(data, dict) else data
        for e in items:
            if not isinstance(e, dict):
                continue
            disc = e.get("discipline") or {}
            disc_name = disc.get("name") if isinstance(disc, dict) else str(disc)
            if "картинг" not in (disc_name or "").lower():
                continue
            loc = e.get("location") if isinstance(e.get("location"), dict) else {}
            reg = e.get("region") if isinstance(e.get("region"), dict) else {}
            status_obj = e.get("status") if isinstance(e.get("status"), dict) else {}
            status_raw = clean_spaces(status_obj.get("name") or "")
            status = "planned"
            if "отмен" in status_raw.lower():
                status = "cancelled"
            elif "перенос" in status_raw.lower():
                status = "postponed"
            classes: list[str] = []
            cls_map = e.get("classes") or {}
            if isinstance(cls_map, dict):
                for arr in cls_map.values():
                    for item in arr or []:
                        if isinstance(item, dict):
                            nm = clean_spaces(item.get("full_name") or item.get("short_name") or "")
                        else:
                            nm = clean_spaces(str(item))
                        if nm and nm not in classes:
                            classes.append(nm)
            tournaments = e.get("tournaments") or []
            series = ", ".join(
                clean_spaces(t.get("full_name") or t.get("short_name") or "")
                for t in tournaments
                if isinstance(t, dict) and (t.get("full_name") or t.get("short_name"))
            )
            attachments = []
            for a in e.get("attachment") or []:
                if isinstance(a, dict) and a.get("url"):
                    attachments.append({"url": a["url"], "name": a.get("original_name") or a.get("name") or ""})
            location = clean_spaces(loc.get("name") or "")
            notes = []
            if status_raw:
                notes.append(f"Статус РАФ: {status_raw}")
            ev = make_event(
                source_id="raf_su",
                external_key=f"raf:{e.get('id')}",
                title=e.get("name") or "",
                series=series,
                discipline="Картинг",
                date_from=str(e.get("date_from") or "")[:10],
                date_to=str(e.get("date_to") or "")[:10],
                city=location,
                region=clean_spaces(reg.get("name") or ""),
                location=location,
                classes=classes,
                status=status,
                source_url="https://raf.su/calendars",
                notes=notes,
                attachments=attachments,
            )
            events.append(ev)
        if page >= last_page:
            break
        page += 1
    return events, warnings


def _smp_parse_date(raw: str, ended: bool) -> tuple[date, date] | None:
    s = clean_spaces(raw).upper().replace("–", "-").replace("—", "-")
    s = re.sub(r"\s+", " ", s)
    # 30 ОКТЯБРЯ - 1 НОЯБРЯ
    m = re.fullmatch(r"(\d{1,2})\s+([А-ЯЁ]+)\s*-\s*(\d{1,2})\s+([А-ЯЁ]+)", s)
    if m:
        d1, mon1, d2, mon2 = int(m.group(1)), ru_month(m.group(2)), int(m.group(3)), ru_month(m.group(4))
        if not mon1 or not mon2:
            return None
        start = infer_year_for_event(d1, mon1, ended)
        end = date(start.year, mon2, d2)
        if end < start:
            end = date(start.year + 1, mon2, d2)
        return start, end
    # 15-17 ЯНВАРЯ
    m = re.fullmatch(r"(\d{1,2})\s*-\s*(\d{1,2})\s+([А-ЯЁ]+)", s)
    if m:
        d1, d2, mon = int(m.group(1)), int(m.group(2)), ru_month(m.group(3))
        if not mon:
            return None
        start = infer_year_for_event(d1, mon, ended)
        end = date(start.year, mon, d2)
        if end < start:
            end = date(start.year, mon + 1 if mon < 12 else 1, d2)
        return start, end
    m = re.fullmatch(r"(\d{1,2})\s+([А-ЯЁ]+)", s)
    if m:
        mon = ru_month(m.group(2))
        if not mon:
            return None
        d = infer_year_for_event(int(m.group(1)), mon, ended)
        return d, d
    return None


def _smp_extract_links(card: Any) -> list[dict[str, str]]:
    attachments: list[dict[str, str]] = []
    for lc in card.select("link-component"):
        val = lc.get(":links")
        if not val:
            continue
        try:
            parsed = json.loads(html_lib.unescape(val))
        except Exception:  # noqa: BLE001
            continue
        stack = [parsed]
        while stack:
            obj = stack.pop()
            if isinstance(obj, dict):
                path = obj.get("path")
                if isinstance(path, str) and path.startswith("http") and path.lower().endswith(".pdf"):
                    attachments.append({"url": path, "name": clean_spaces(str(obj.get("name") or ""))})
                else:
                    stack.extend(obj.values())
            elif isinstance(obj, list):
                stack.extend(obj)
    # убираем дубли
    seen = set()
    result = []
    for a in attachments:
        if a["url"] in seen:
            continue
        seen.add(a["url"])
        result.append(a)
    return result


def _parse_smp_page(text: str, url: str, default_category: str = "") -> tuple[list[dict[str, Any]], list[str]]:
    events: list[dict[str, Any]] = []
    warnings: list[str] = []
    soup = BeautifulSoup(text, "lxml")
    for card in soup.select(".competitions-grid-item"):
        header = card.select_one(".competitions-grid-header")
        h2 = card.select_one(".competitions-grid-item-title")
        if not header or not h2:
            continue
        cat_p = header.find("p")
        category = clean_spaces(cat_p.get_text(" ", strip=True) if cat_p else "")
        if not category:
            category = default_category
        city = clean_spaces(h2.get_text(" ", strip=True))
        ended = "is-end" in (card.get("class") or []) or "закончились" in card.get_text(" ", strip=True).lower()
        ps = [
            clean_spaces(p.get_text(" ", strip=True))
            for p in card.select(".competitions-grid-item-address p.item-text-white")
        ]
        date_raw = ""
        location_parts: list[str] = []
        for p_text in ps:
            if not date_raw and re.search(r"\d", p_text):
                date_raw = p_text
            elif p_text:
                location_parts.append(p_text)
        parsed = _smp_parse_date(date_raw, ended) if date_raw else None
        if not parsed:
            warnings.append(f"SMP: не разобрана дата «{date_raw}» у «{category} / {city}»")
            continue
        d_from, d_to = parsed
        location = ", ".join(location_parts)
        stage = " / ".join(
            clean_spaces(x.get_text(" ", strip=True))
            for x in card.select(".competitions-grid-item-stage")
            if clean_spaces(x.get_text(" ", strip=True))
        )
        title = f"{category} — {stage}" if stage else category
        discipline = "Формула 4" if "формула 4" in category.lower() else "Картинг"
        event_type = "competition"
        if "тест" in stage.lower() or "разгон" in stage.lower():
            event_type = "test"
        notes = []
        if ended:
            notes.append("Соревнования закончились (по данным источника)")
        # Один и тот же этап на /calendar и на странице серии может иметь
        # разные подписи стадии («Первый этап» / «1 этап SMP KARTING»).
        key = "smp:" + short_hash(iso(d_from), iso(d_to), city, category)
        ev = make_event(
            source_id="smpkarting",
            external_key=key,
            title=title,
            series=category,
            discipline=discipline,
            date_from=iso(d_from),
            date_to=iso(d_to),
            city=city,
            location=location,
            stage=stage,
            status="finished" if ended else "planned",
            event_type=event_type,
            is_official=event_type != "test",
            source_url=url,
            notes=notes,
            attachments=_smp_extract_links(card),
        )
        events.append(ev)
    return events, warnings


def parse_smp(c: Collector) -> tuple[list[dict[str, Any]], list[str]]:
    events: list[dict[str, Any]] = []
    warnings: list[str] = []
    first_url = "https://smpkarting.ru/calendar/"
    first_html = c.text("smpkarting", first_url, timeout=60)
    pages: list[tuple[str, str]] = [(first_url, first_html)]
    page_urls: list[str] = []
    soup = BeautifulSoup(first_html, "lxml")
    for a in soup.select(".paginator-item[href]"):
        href = a.get("href") or ""
        if re.search(r"/p\d+$", href):
            page_urls.append(href)
    # Сохраняем порядок и уникальность.
    seen_urls = {first_url}
    for u in page_urls:
        if u not in seen_urls:
            seen_urls.add(u)
            pages.append((u, c.text("smpkarting", u, timeout=60)))
    for url, html_text in pages:
        evs, warns = _parse_smp_page(html_text, url)
        events.extend(evs)
        warnings.extend(warns)

    # Серии (для полноты; дубли отсеются external_key).
    series_pages = [
        ("https://smpkarting.ru/competitions/cempionat-rossii-po-kartingu/calendar", "Чемпионат и Первенство России"),
        ("https://smpkarting.ru/competitions/akademiya-raf/calendar", "Академия РАФ"),
        ("https://smpkarting.ru/competitions/vserossiiskie-sorevnovaniia/calendar", "Всероссийские соревнования"),
        ("https://smpkarting.ru/competitions/kubok-rossii/calendar", "Кубок России"),
        ("https://smpkarting.ru/competitions/mezhdunarodnye-sorevnovaniya/calendar", "Кубок Содружества"),
        ("https://smpkarting.ru/competitions/formula-4/calendar", "Формула 4"),
    ]
    for base_url, default_category in series_pages:
        try:
            html_text = c.text("smpkarting", base_url, timeout=60)
        except Exception as exc:  # noqa: BLE001
            warnings.append(f"SMP: не удалось открыть {base_url}: {exc}")
            continue
        evs, warns = _parse_smp_page(html_text, base_url, default_category)
        events.extend(evs)
        warnings.extend(warns)
        s = BeautifulSoup(html_text, "lxml")
        next_links = {
            a.get("href") for a in s.select(".paginator-item[href]")
            if re.search(r"/p\d+$", a.get("href") or "")
        }
        for next_url in sorted(next_links):
            try:
                evs2, warns2 = _parse_smp_page(
                    c.text("smpkarting", next_url, timeout=60), next_url, default_category
                )
                events.extend(evs2)
                warnings.extend(warns2)
            except Exception as exc:  # noqa: BLE001
                warnings.append(f"SMP: не удалось открыть {next_url}: {exc}")
    return events, warnings


def parse_fkrussia(c: Collector) -> tuple[list[dict[str, Any]], list[str]]:
    events: list[dict[str, Any]] = []
    warnings: list[str] = []
    url = "https://fkrussia.com/wp-json/wp/v2/pages/17"
    raw = c.fetch("fkrussia", url, ext="json")
    payload = json.loads(raw.decode("utf-8"))
    html_text = (payload.get("content") or {}).get("rendered") or ""
    soup = BeautifulSoup(html_text, "lxml")
    for item in soup.select("li.rs-item"):
        cat = clean_spaces(item.get("data-category") or "")
        if cat not in FKRUSSIA_KARTING_CATEGORIES:
            continue
        day_text = clean_spaces((item.select_one(".rs-date__day") or _empty_tag()).get_text(" ", strip=True))
        month_text = clean_spaces((item.select_one(".rs-date__month") or _empty_tag()).get_text(" ", strip=True))
        title_el = item.select_one(".rs-content__title")
        meta_el = item.select_one(".rs-content__meta")
        title = clean_spaces(title_el.get_text(" ", strip=True) if title_el else "")
        location = clean_spaces(meta_el.get_text(" ", strip=True) if meta_el else "")
        year_m = re.search(r"(\d{4})", month_text)
        month_word = month_text.split("·")[0].strip() if month_text else ""
        month_num = ru_month(month_word, nominative=True)
        if not year_m or not month_num:
            warnings.append(f"fkrussia: не разобрана дата «{day_text} {month_text}» у «{title}»")
            continue
        year = int(year_m.group(1))
        d_from: date | None = None
        d_to: date | None = None
        m = re.fullmatch(r"(\d{1,2})\.(\d{1,2})\s*-\s*(\d{1,2})\.(\d{1,2})", day_text)
        if m:
            d1, m1, d2, m2 = (int(x) for x in m.groups())
            try:
                d_from = date(year, m1, d1)
                d_to = date(year, m2, d2)
                if d_to < d_from:
                    d_to = date(year + 1, m2, d2)
            except ValueError:
                d_from = None
        else:
            m = re.fullmatch(r"(\d{1,2})(?:\s*-\s*(\d{1,2}))?", day_text)
            if m:
                d1 = int(m.group(1))
                d2 = int(m.group(2)) if m.group(2) else d1
                try:
                    d_from = date(year, month_num, d1)
                    d_to = date(year, month_num, d2)
                except ValueError:
                    d_from = None
        if not d_from or not d_to:
            warnings.append(f"fkrussia: не разобраны даты «{day_text} / {month_text}» у «{title}»")
            continue
        is_test = any(w in title.lower() for w in ("тест", "разгон"))
        notes = []
        if is_test:
            notes.append("Тесты/разгоны — не соревнование")
        if location == "—":
            location = ""
        events.append(
            make_event(
                source_id="fkrussia",
                external_key="fkrussia:" + short_hash(cat, title, day_text, month_text, location),
                title=title,
                series=cat,
                discipline="Картинг",
                date_from=iso(d_from),
                date_to=iso(d_to),
                city=location,
                location=location,
                status="planned",
                event_type="test" if is_test else "competition",
                is_official=not is_test,
                source_url="https://fkrussia.com/kalendar",
                notes=notes,
            )
        )
    return events, warnings


class _EmptyTag:
    def get_text(self, *args: Any, **kwargs: Any) -> str:  # noqa: ARG002
        return ""


def _empty_tag() -> _EmptyTag:
    return _EmptyTag()


def parse_photokarting(c: Collector) -> tuple[list[dict[str, Any]], list[str]]:
    events: list[dict[str, Any]] = []
    warnings: list[str] = []
    url = "https://photokarting.ru/wp-json/wp/v2/pages?slug=all-events"
    raw = c.fetch("photokarting", url, ext="json")
    payload = json.loads(raw.decode("utf-8"))
    if not isinstance(payload, list) or not payload:
        return events, ["photokarting: пустой ответ REST"]
    html_text = (payload[0].get("content") or {}).get("rendered") or ""
    soup = BeautifulSoup(html_text, "lxml")
    for card in soup.select(".ep-slide-item"):
        a = card.select_one(".ep-box-title a")
        if not a:
            continue
        title = clean_spaces(a.get_text(" ", strip=True))
        venue_el = card.select_one(".ep-box-card-venue")
        venue = clean_spaces(venue_el.get_text(" ", strip=True) if venue_el else "")
        start_text = clean_spaces(
            (card.select_one(".ep-card-event-date-start") or _empty_tag()).get_text(" ", strip=True)
        )
        desc_text = clean_spaces(
            (card.select_one(".ep-box-card-desc") or _empty_tag()).get_text(" ", strip=True)
        )
        start_m = re.search(r"(\d{1,2})\s+([а-яё]+),?\s+(\d{4})", start_text.lower())
        if not start_m:
            warnings.append(f"photokarting: не разобрана дата у «{title}»")
            continue
        day1 = int(start_m.group(1))
        month = ru_month(start_m.group(2))
        year = int(start_m.group(3))
        if not month:
            warnings.append(f"photokarting: не распознан месяц у «{title}»")
            continue
        day2 = day1
        desc_m = re.search(r"(\d{1,2})\s*[-–]\s*(\d{1,2})\s+([а-яё]+)", desc_text.lower())
        if desc_m and ru_month(desc_m.group(3)) == month:
            day2 = int(desc_m.group(2))
        try:
            d_from = date(year, month, day1)
            d_to = date(year, month, day2)
        except ValueError:
            warnings.append(f"photokarting: некорректная дата у «{title}»")
            continue
        href = a.get("href") or "https://photokarting.ru/all-events"
        event_id_m = re.search(r"event=(\d+)", href)
        key = f"photokarting:{event_id_m.group(1)}" if event_id_m else "photokarting:" + short_hash(title, venue, iso(d_from))
        city, track = "", ""
        if "," in venue:
            city = clean_spaces(venue.split(",")[0])
            track = clean_spaces(",".join(venue.split(",")[1:]))
        else:
            city = venue
        events.append(
            make_event(
                source_id="photokarting",
                external_key=key,
                title=title,
                series="Картинг",
                date_from=iso(d_from),
                date_to=iso(d_to),
                city=city,
                track=track,
                location=venue,
                source_url=href,
            )
        )
    return events, warnings


def parse_fasm(c: Collector) -> tuple[list[dict[str, Any]], list[str]]:
    events: list[dict[str, Any]] = []
    warnings: list[str] = []
    url = "https://fasm.su/calendar2026/"
    text = c.text("fasm", url, timeout=60)
    soup = BeautifulSoup(text, "lxml")
    rows = soup.find_all("tr")
    header_map: dict[str, int] | None = None
    for row in rows:
        cells = [clean_spaces(cell.get_text(" ", strip=True)) for cell in row.find_all(["td", "th"])]
        lower = [x.lower() for x in cells]
        if any("наименование" in x for x in lower) and any("дата" in x for x in lower):
            header_map = {}
            for idx, name in enumerate(lower):
                if "наименование" in name:
                    header_map["name"] = idx
                elif "дата" in name:
                    header_map["date"] = idx
                elif "место" in name:
                    header_map["place"] = idx
                elif "дисциплин" in name:
                    header_map["discipline"] = idx
                elif "документ" in name or "результат" in name:
                    header_map["status"] = idx
                elif "екп" in name or name == "№":
                    header_map["id"] = idx
            continue
        if header_map is None:
            continue
        if not any("картинг" in x.lower() for x in cells):
            continue
        def cell(key: str) -> str:
            idx = header_map.get(key)
            return cells[idx] if idx is not None and idx < len(cells) else ""
        date_text = cell("date")
        parsed = parse_day_range_dotted(date_text)
        if not parsed:
            warnings.append(f"ФАСМ: не разобрана дата «{date_text}» у «{cell('name')}»")
            continue
        status_raw = cell("status")
        status = "cancelled" if "отмен" in status_raw.lower() else "planned"
        place = cell("place")
        region, city = infer_region_city(place)
        name = cell("name")
        notes = []
        if status == "cancelled":
            notes.append("Отменено (по данным ФАСМ)")
        if "физкультурн" in name.lower():
            notes.append("Физкультурное мероприятие Академии «СМП 4Т»")
        events.append(
            make_event(
                source_id="fasm",
                external_key="fasm:" + (cell("id") or short_hash(name, date_text)),
                title=name,
                series="Картинг (Москва / ЕКП)",
                date_from=iso(parsed[0]),
                date_to=iso(parsed[1]),
                city=city,
                region=region,
                location=place,
                status=status,
                event_type="academy" if "академ" in name.lower() else "competition",
                source_url=url,
                notes=notes,
            )
        )
    if not events:
        warnings.append("ФАСМ: на странице не найдено строк с дисциплиной «картинг»")
    return events, warnings


def parse_fas_so(c: Collector) -> tuple[list[dict[str, Any]], list[str]]:
    events: list[dict[str, Any]] = []
    warnings: list[str] = []
    url = "https://fas-so.ru/discipliny/karting/kalendarnyj-plan-zimnih-oficialnyh-sorevnovanij-2026-2027g-g"
    text = c.text("fas_so", url, timeout=60)
    soup = BeautifulSoup(text, "lxml")
    for row in soup.find_all("tr"):
        cells = [clean_spaces(td.get_text(" ", strip=True)) for td in row.find_all(["td", "th"])]
        if len(cells) < 4:
            continue
        dm = re.search(r"(\d{2}\.\d{2}\.\d{4})", cells[0])
        if not dm or "этап" not in cells[3].lower():
            continue
        dt = parse_day_month_year(dm.group(1))
        if not dt:
            continue
        city = cells[1]
        classes_raw = cells[2]
        classes: list[str] = []
        for cls in re.findall(r"«([^»]+)»", classes_raw):
            cls = clean_spaces(cls)
            if cls and cls.lower() not in {"национальный"} and cls not in classes:
                classes.append(cls)
        full_title = clean_spaces(cells[3])
        # Вставляем разделитель между двумя соревнованиями в одной строке.
        display_title = re.sub(
            r"(этап)\s+(Областные соревнования)", r"\1; \2", full_title
        )
        stages = []
        for st in re.findall(r"(\d+)\s*этап", full_title, flags=re.I):
            if f"{st} этап" not in stages:
                stages.append(f"{st} этап")
        status = "cancelled" if "отмен" in full_title.lower() else ("postponed" if "перенос" in full_title.lower() else "planned")
        events.append(
            make_event(
                source_id="fas_so",
                external_key="fas_so:" + short_hash(iso(dt), city, stages, display_title[:80]),
                title=display_title,
                series="Кубок Свердловской области; Областные соревнования",
                date_from=iso(dt),
                date_to=iso(dt),
                city=city,
                region="Свердловская область",
                classes=classes,
                stage=" / ".join(stages),
                status=status,
                source_url=url,
            )
        )
    return events, warnings


def parse_rafkhv(c: Collector) -> tuple[list[dict[str, Any]], list[str]]:
    events: list[dict[str, Any]] = []
    warnings: list[str] = []
    url = (
        "https://docs.google.com/spreadsheets/d/"
        "1YMWXslf5YtirPbPSxdk-qLbhQLoBv7VM40__CyrCYcw/export?format=csv&gid=2007446987"
    )
    raw = c.fetch("rafkhv", url, ext="csv", timeout=60)
    text = raw.decode("utf-8-sig", errors="replace")
    rows = list(csv.reader(text.splitlines()))
    header: dict[str, int] | None = None
    for row in rows:
        raw_cells = list(row)
        cells = [clean_spaces(x) for x in raw_cells]
        upper = [x.upper() for x in cells]
        if "ДАТА" in upper and "ДИСЦИПЛИНА" in upper:
            header = {name: idx for idx, name in enumerate(upper)}
            continue
        if header is None:
            continue
        def get(name: str) -> str:
            idx = header.get(name)
            return clean_spaces(cells[idx]) if idx is not None and idx < len(cells) else ""
        def raw_get(name: str) -> str:
            idx = header.get(name)
            return raw_cells[idx] if idx is not None and idx < len(raw_cells) else ""
        if get("ДИСЦИПЛИНА").upper() != "КАРТИНГ":
            continue
        date_text = get("ДАТА")
        parsed = parse_day_range_dotted(date_text)
        if not parsed:
            continue
        name_raw = raw_get("НАЗВАНИЕ")
        status_raw = raw_get("СТАТУС")
        title_source = name_raw if name_raw.strip() else status_raw
        title = re.sub(r"\s{2,}", "; ", title_source.strip()).strip(" ;")
        location = re.sub(r"\s{2,}", ", ", raw_get("МЕСТО ПРОВЕДЕНИЯ").strip()).strip(" ,")
        organizer = re.sub(r"\s{2,}", ", ", raw_get("ОТВЕТСТВЕННЫЕ ЗА ПРОВЕДЕНИЕ").strip()).strip(" ,")
        stage_num = get("ЭТАП")
        stage = f"{stage_num} этап" if stage_num else ""
        city = "Хабаровск" if "хабаровск" in location.lower() else ""
        track = "Арена Ерофей" if "арена ерофей" in location.lower() else ""
        events.append(
            make_event(
                source_id="rafkhv",
                external_key="rafkhv:" + short_hash(date_text, title, stage, location),
                title=title,
                series=title,
                date_from=iso(parsed[0]),
                date_to=iso(parsed[1]),
                city=city,
                region="Хабаровский край",
                track=track,
                location=location,
                organizer=organizer,
                stage=stage,
                source_url=url,
                notes=["Источник: РОО «ФАС ХК», вкладка Google Sheets «КАРТИНГ 2026» (gid=2007446987)"],
            )
        )
    return events, warnings


def parse_72sport(c: Collector) -> tuple[list[dict[str, Any]], list[str]]:
    events: list[dict[str, Any]] = []
    warnings: list[str] = []
    cal_url = "https://72sport.org/calendar/"
    cal_text = c.text("72sport", cal_url, timeout=60)
    soup = BeautifulSoup(cal_text, "lxml")
    event_urls: list[str] = []
    for a in soup.find_all("a", href=True):
        text_low = a.get_text(" ", strip=True).lower()
        href = a["href"]
        if ("картинг" in text_low or "karting" in href.lower()) and "/calendar/" in href:
            if href.startswith("http"):
                full = href
            else:
                full = requests.compat.urljoin(cal_url, href)
            if full not in event_urls and "chempionat-tumenskoi" in full:
                event_urls.append(full)
    if not event_urls:
        event_urls = [
            "https://72sport.org/calendar/chempionat-tumenskoi-oblasti-po-avtomobilnomu-sportu-karting-1-3-etap/"
        ]
    for event_url in event_urls:
        page = c.text("72sport", event_url, timeout=60)
        s = BeautifulSoup(page, "lxml")
        h1 = s.find("h1")
        title = clean_spaces(h1.get_text(" ", strip=True) if h1 else (s.title.get_text(" ", strip=True) if s.title else ""))
        text_now = clean_spaces(s.get_text(" ", strip=True))
        dm = re.search(r"С\s+(\d{2})-(\d{2})-(\d{4})\s+по\s+(\d{2})-(\d{2})-(\d{4})", text_now)
        if not dm:
            warnings.append(f"72sport: не разобраны даты у {event_url}")
            continue
        d_from = date(int(dm.group(3)), int(dm.group(2)), int(dm.group(1)))
        d_to = date(int(dm.group(6)), int(dm.group(5)), int(dm.group(4)))
        org_m = re.search(
            r"Организатор:\s*(.*?)(?:\s+Место проведения:|\s+Дата проведения:|\s+Вид спорта:|\s+Федерация:|$)",
            text_now,
        )
        loc_m = re.search(
            r"Место проведения:\s*(.*?)(?:\s+Дата проведения:|\s+Вид спорта:|\s+Федерация:|$)",
            text_now,
        )
        organizer = clean_spaces(org_m.group(1)) if org_m else ""
        location = clean_spaces(loc_m.group(1)) if loc_m else ""
        region, city = infer_region_city(location)
        if not region and "Тюменская область" in text_now:
            region = "Тюменская область"
        slug = event_url.rstrip("/").split("/")[-1]
        stage = ""
        stage_m = re.search(r"(\d+\s*[-–]\s*\d+\s*этап)", title)
        if stage_m:
            stage = clean_spaces(stage_m.group(1))
        events.append(
            make_event(
                source_id="72sport",
                external_key="72sport:" + slug,
                title=title,
                series="Чемпионат Тюменской области по автомобильному спорту",
                date_from=iso(d_from),
                date_to=iso(d_to),
                city=city,
                region=region or "Тюменская область",
                location=location,
                organizer=organizer,
                stage=stage,
                source_url=event_url,
            )
        )
    return events, warnings


def parse_kuzbass(c: Collector) -> tuple[list[dict[str, Any]], list[str]]:
    events: list[dict[str, Any]] = []
    warnings: list[str] = []
    cal_url = "https://autodrom-kuzbass.ru/calendar/"
    cal_text = c.text("kuzbass", cal_url, timeout=60)
    soup = BeautifulSoup(cal_text, "lxml")
    event_urls: list[str] = []
    for a in soup.find_all("a", href=True):
        href = a["href"]
        if "/events/" not in href:
            continue
        text_low = a.get_text(" ", strip=True).lower()
        if "картинг" not in text_low:
            continue
        full = requests.compat.urljoin(cal_url, href)
        if full not in event_urls:
            event_urls.append(full)
    dates_seen: dict[str, str] = {}
    for event_url in event_urls:
        event_id_m = re.search(r"/events/(\d+)/?", event_url)
        event_id = event_id_m.group(1) if event_id_m else short_hash(event_url)
        page = c.text("kuzbass", event_url, timeout=60)
        s = BeautifulSoup(page, "lxml")
        text_now = clean_spaces(s.get_text(" ", strip=True))
        date_m = re.search(
            r"(\d{1,2})\s+(января|февраля|марта|апреля|мая|июня|июля|августа|сентября|октября|ноября|декабря)\s+(\d{4})\s+года",
            text_now.lower(),
        )
        if not date_m:
            warnings.append(f"Кузбасс: не разобрана дата на {event_url}")
            continue
        dt = date(int(date_m.group(3)), RU_MONTHS[date_m.group(2)], int(date_m.group(1)))
        stage_m = re.search(r"(\d+)-?й\s+этап", text_now.lower())
        stage = f"{stage_m.group(1)} этап" if stage_m else ""
        desc_m = re.search(r"состоится\s+(.*?)!", text_now, flags=re.I)
        title = ""
        if desc_m:
            title = clean_spaces(desc_m.group(1))
            title = title[0].upper() + title[1:] if title else title
        if not title:
            title = f"Первенство и Чемпионат Кузбасса по картингу — {stage}"
        if iso(dt) in dates_seen and dates_seen[iso(dt)] != event_id:
            warnings.append(
                f"Кузбасс: у событий {dates_seen[iso(dt)]} и {event_id} одинаковая дата {iso(dt)} — проверить по регламенту"
            )
        dates_seen[iso(dt)] = event_id
        events.append(
            make_event(
                source_id="kuzbass",
                external_key=f"kuzbass:{event_id}",
                title=title,
                series="Первенство и Чемпионат Кузбасса по картингу",
                date_from=iso(dt),
                date_to=iso(dt),
                city="Топки",
                region="Кемеровская область",
                track="СТК «Кузбасский автодром»",
                location="СТК «Кузбасский автодром», г. Топки",
                stage=stage,
                source_url=event_url,
                notes=["Зимний сезон 2027" if "зимн" in text_now.lower() else ""],
            )
        )
    if not event_urls:
        warnings.append("Кузбасс: на странице календаря не найдено событий по картингу")
    return events, warnings


def parse_front_wd(c: Collector) -> tuple[list[dict[str, Any]], list[str]]:
    events: list[dict[str, Any]] = []
    warnings: list[str] = []
    url = "https://front-wd.ru/karting.html"
    raw = c.fetch("front_wd", url, ext="html", timeout=60)
    text = raw.decode("cp1251", errors="replace")
    soup = BeautifulSoup(text, "lxml")
    full_text = clean_spaces(soup.get_text(" ", strip=True))
    location = 'п. Овощной, Азовский район, картодром "Лемар"'
    region = "Ростовская область"
    city = "п. Овощной"
    track = "Лемар"

    stage_links: dict[int, str] = {}
    cup_link = url
    for a in soup.find_all("a", href=True):
        t = clean_spaces(a.get_text(" ", strip=True))
        href = requests.compat.urljoin(url, a["href"])
        m = re.search(r"(\d+)\s*этап", t)
        if m and "karting" in href.lower():
            stage_links[int(m.group(1))] = href
        elif "кубок" in t.lower() and "karting" in href.lower():
            cup_link = href

    for m in re.finditer(
        r"(\d+)\s*этап:\s*(\d{1,2})(?:\s*[-–]\s*(\d{1,2}))?\s+(января|февраля|марта|апреля|мая|июня|июля|августа|сентября|октября|ноября|декабря)\s+(\d{4})",
        full_text.lower(),
    ):
        stage_num = int(m.group(1))
        d1 = int(m.group(2))
        d2 = int(m.group(3) or d1)
        month = RU_MONTHS[m.group(4)]
        year = int(m.group(5))
        events.append(
            make_event(
                source_id="front_wd",
                external_key=f"front_wd:stage-{stage_num}-{year}",
                title=f"Чемпионат и Первенство Ростовской области по картингу, {stage_num} этап",
                series="Чемпионат и Первенство Ростовской области по картингу",
                date_from=iso(date(year, month, d1)),
                date_to=iso(date(year, month, d2)),
                city=city,
                region=region,
                track=track,
                location=location,
                stage=f"{stage_num} этап",
                source_url=stage_links.get(stage_num, url),
            )
        )
    cup_m = re.search(
        r"кубок\s+ростовской\s+области[^:]*:\s*(\d{1,2})(?:\s*[-–]\s*(\d{1,2}))?\s+(января|февраля|марта|апреля|мая|июня|июля|августа|сентября|октября|ноября|декабря)\s+(\d{4})",
        full_text.lower(),
    )
    if cup_m:
        d1 = int(cup_m.group(1))
        d2 = int(cup_m.group(2) or d1)
        month = RU_MONTHS[cup_m.group(3)]
        year = int(cup_m.group(4))
        events.append(
            make_event(
                source_id="front_wd",
                external_key=f"front_wd:cup-{year}",
                title="Кубок Ростовской области по картингу",
                series="Кубок Ростовской области по картингу",
                date_from=iso(date(year, month, d1)),
                date_to=iso(date(year, month, d2)),
                city=city,
                region=region,
                track=track,
                location=location,
                source_url=cup_link,
            )
        )
    if not events:
        warnings.append("front-wd.ru: не найдено соревнований в тексте страницы")
    return events, warnings


def _sochi_match_date(text: str) -> tuple[date, date, str] | None:
    s = clean_spaces(text)
    m = re.match(
        r"^(\d{1,2})\.(\d{1,2})\s*[-–]\s*(\d{1,2})\s+([а-яё]+)\s+(\d{4})(?:г\.?|$)",
        s.lower(),
    )
    if m:
        d1, mon1 = int(m.group(1)), int(m.group(2))
        d2 = int(m.group(3))
        mon2 = ru_month(m.group(4))
        year = int(m.group(5))
        if mon2:
            start = date(year, mon1, d1)
            end = date(year, mon2, d2)
            if end < start:
                end = date(year + 1, mon2, d2)
            return start, end, m.group(0)
    m = re.match(
        r"^(\d{1,2})\s*[-–]\s*(\d{1,2})\s+([а-яё]+)\s+(\d{4})(?:г\.?|$)",
        s.lower(),
    )
    if m:
        d1, d2 = int(m.group(1)), int(m.group(2))
        mon = ru_month(m.group(3))
        year = int(m.group(4))
        if mon:
            return date(year, mon, d1), date(year, mon, d2), m.group(0)
    return None


def parse_sochi(c: Collector) -> tuple[list[dict[str, Any]], list[str]]:
    events: list[dict[str, Any]] = []
    warnings: list[str] = []
    url = "https://kartingsochi.ru/calendarmeropriytiy"
    text = c.text("sochi", url, timeout=60)
    soup = BeautifulSoup(text, "lxml")
    marker = soup.find(string=lambda x: x and "17-18 октября" in x)
    container = None
    if marker is not None:
        container = marker.parent
        while container is not None and "nh-features__text" not in (container.get("class") or []):
            container = container.parent
    if container is None:
        warnings.append("Сочи: не найден блок календаря")
        return events, warnings

    records: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for p in container.find_all("p"):
        raw_p = clean_spaces(p.get_text(" ", strip=True))
        if not raw_p:
            continue
        parsed = _sochi_match_date(raw_p)
        if parsed:
            if current:
                records.append(current)
            rest = raw_p[len(parsed[2]):].strip(" .;:-")
            current = {"start": parsed[0], "end": parsed[1], "parts": [rest] if rest else [], "raw": parsed[2]}
        elif current is not None:
            current["parts"].append(raw_p)
    if current:
        records.append(current)

    for rec in records:
        body = clean_spaces(" ".join(rec["parts"]))
        body = body.replace("Сочи Пластунка", " ")
        body = clean_spaces(body)
        classes: list[str] = []
        cls_m = re.search(r"\(классы\s*(.*?)\)", body, flags=re.I)
        if cls_m:
            classes = [clean_spaces(x) for x in cls_m.group(1).split(",") if clean_spaces(x)]
            title = clean_spaces(body[:cls_m.start()]).strip(" -–,;")
        else:
            title = body.strip(" -–,;")
        if not title:
            continue
        d_from: date = rec["start"]
        d_to: date = rec["end"]
        notes = []
        if d_to < TODAY and d_to.year == TODAY.year and TODAY.month >= 11 and d_to.month <= 2:
            notes.append("На сайте указан 2026 год, но по контексту это январь 2027 — год исправлен")
            warnings.append(f"Сочи: «{title}» — в источнике {rec['raw']}, год исправлен на 2027")
            d_from = d_from.replace(year=d_from.year + 1)
            d_to = d_to.replace(year=d_to.year + 1)
        events.append(
            make_event(
                source_id="sochi",
                external_key="sochi:" + short_hash(rec["raw"], title, ",".join(classes)),
                title=title,
                series="Картинг в Сочи (Пластунка)",
                date_from=iso(d_from),
                date_to=iso(d_to),
                city="Сочи",
                region="Краснодарский край",
                track="Картодром Пластунка",
                location="Сочи, с. Пластунка, Бригадный переулок, 1",
                classes=classes,
                source_url=url,
                notes=notes,
            )
        )
    return events, warnings


def parse_famsrt(c: Collector) -> tuple[list[dict[str, Any]], list[str]]:
    events: list[dict[str, Any]] = []
    warnings: list[str] = []
    url = "https://famsrt.ru/karting/"
    headers = {"Cookie": "beget=begetok"}
    text = c.text("famsrt", url, headers=headers, timeout=60)
    soup = BeautifulSoup(text, "lxml")
    year_m = re.search(r"Календарь\s+соревнований\s+(\d{4})", clean_spaces(soup.get_text(" ", strip=True)))
    year = int(year_m.group(1)) if year_m else TODAY.year
    table = soup.find("table")
    if not table:
        warnings.append("ФАМС РТ: таблица календаря не найдена")
        return events, warnings
    detail_cache: dict[str, str] = {}
    for row in table.find_all("tr"):
        link = row.find("a", href=re.compile(r"/event/\d+"))
        if not link:
            continue
        cells = [clean_spaces(td.get_text(" ", strip=True)) for td in row.find_all("td")]
        if len(cells) < 4:
            continue
        date_cell = cells[0]
        dt_m = re.search(r"(\d{1,2})(?:\s*[–-]\s*(\d{1,2}))?\s+([а-яё]+)", date_cell.lower())
        if not dt_m:
            warnings.append(f"ФАМС РТ: не разобрана дата «{date_cell}»")
            continue
        d1 = int(dt_m.group(1))
        d2 = int(dt_m.group(2) or d1)
        month = RU_MONTHS.get(dt_m.group(3))
        if not month:
            warnings.append(f"ФАМС РТ: не распознан месяц «{date_cell}»")
            continue
        try:
            d_from = date(year, month, d1)
            d_to = date(year, month, d2)
        except ValueError:
            warnings.append(f"ФАМС РТ: некорректная дата «{date_cell}»")
            continue
        href = requests.compat.urljoin(url, link["href"])
        event_id_m = re.search(r"/event/(\d+)", href)
        event_id = event_id_m.group(1) if event_id_m else short_hash(href)
        title = ""
        if href not in detail_cache:
            try:
                detail_html = c.text("famsrt", href, headers=headers, timeout=60, ext="html")
                ds = BeautifulSoup(detail_html, "lxml")
                h1 = ds.find("h1")
                detail_cache[href] = clean_spaces(h1.get_text(" ", strip=True) if h1 else "")
            except Exception as exc:  # noqa: BLE001
                warnings.append(f"ФАМС РТ: не открылась карточка {href}: {exc}")
                detail_cache[href] = ""
        title = detail_cache[href] or clean_spaces(link.get_text(" ", strip=True))
        location = cells[3] if len(cells) > 3 else ""
        region, city = infer_region_city(location)
        if not city:
            m = re.match(r"(?:г\.|пгт\.|п\.|с\.)\s*([^,\s]+(?:\s+[^,\s]+)?)", location)
            if m:
                city = clean_spaces(m.group(1))
        track = ""
        tr_m = re.search(r"Картодром\s*«([^»]+)»", location)
        if tr_m:
            track = clean_spaces(tr_m.group(1))
        status = "cancelled" if "отмен" in row.get_text(" ", strip=True).lower() else "planned"
        is_ceremony = "церемон" in title.lower() or "награжд" in title.lower()
        notes = []
        if "перенес" in date_cell.lower():
            notes.append(f"В источнике: {date_cell}")
        if status == "cancelled":
            notes.append("Отменено (по данным ФАМС РТ)")
        if is_ceremony:
            notes.append("Церемония награждения — не соревнование")
        events.append(
            make_event(
                source_id="famsrt",
                external_key=f"famsrt:{event_id}",
                title=title,
                series="Картинг в Татарстане",
                date_from=iso(d_from),
                date_to=iso(d_to),
                city=city,
                region=region or "Республика Татарстан",
                track=track,
                location=location,
                status=status,
                event_type="ceremony" if is_ceremony else "competition",
                is_official=not is_ceremony,
                source_url=href,
                notes=notes,
            )
        )
    return events, warnings


def parse_prosport11(c: Collector) -> tuple[list[dict[str, Any]], list[str]]:
    events: list[dict[str, Any]] = []
    warnings: list[str] = []
    url = "https://prosport11.ru/calendar/2739"
    text = c.text("prosport11", url, timeout=60)
    soup = BeautifulSoup(text, "lxml")
    h1 = soup.find("h1")
    title = clean_spaces(h1.get_text(" ", strip=True) if h1 else "")
    full_text = clean_spaces(soup.get_text(" ", strip=True))
    dt = parse_day_month_year(full_text)
    if not dt:
        warnings.append("prosport11: не найдена дата события")
        return events, warnings
    city = "Сыктывкар" if "сыктывкар" in full_text.lower() else ""
    location = "Сыктывкар, Октябрьский просп., д.131/3, ТРЦ «ИЮНЬ»"
    org_m = re.search(r"Организаторы:\s*(.*?)(?:\s+Новости|\s+Ещё новости|$)", full_text, flags=re.I)
    organizer = clean_spaces(org_m.group(1)).strip(" ;-") if org_m else ""
    if "федерация автомобильного спорта Республики Коми" not in organizer.lower():
        if "организатор" not in full_text.lower():
            organizer = "РОО «Федерация автомобильного спорта Республики Коми»"
    events.append(
        make_event(
            source_id="prosport11",
            external_key="prosport11:2739",
            title=title,
            series="Открытый Кубок Республики Коми по картингу",
            date_from=iso(dt),
            date_to=iso(dt),
            city=city,
            region="Республика Коми",
            location=location,
            organizer=organizer,
            source_url=url,
        )
    )
    return events, warnings


def parse_fasmo(c: Collector) -> tuple[list[dict[str, Any]], list[str]]:
    warnings: list[str] = []
    url = "https://fasmo.su/karting"
    text = c.text("fasmo", url, timeout=60)
    soup = BeautifulSoup(text, "lxml")
    page_text = clean_spaces(soup.get_text(" ", strip=True)).lower()
    if "страница в разработке" in page_text or "работаем над этой страницей" in page_text:
        warnings.append(
            "ФАСМО: раздел «Календарь» на странице картинга — заглушка «Страница в разработке»; событий не найдено."
        )
    else:
        warnings.append("ФАСМО: календарь картинга на странице не обнаружен; проверять вручную.")
    return [], warnings


# ---------------------------------------------------------------------------
# Дедупликация и канонизация
# ---------------------------------------------------------------------------

ORDINAL_STAGE = {
    "первый": 1, "первая": 1, "первое": 1,
    "второй": 2, "вторая": 2, "второе": 2,
    "третий": 3, "третья": 3, "третье": 3,
    "четвертый": 4, "четвертая": 4, "четвертое": 4,
    "пятый": 5, "пятая": 5, "пятое": 5,
    "шестой": 6, "шестая": 6, "шестое": 6,
    "седьмой": 7, "седьмая": 7, "седьмое": 7,
    "восьмой": 8, "восьмая": 8, "восьмое": 8,
    "девятый": 9, "девятая": 9, "девятое": 9,
    "десятый": 10, "десятая": 10, "десятое": 10,
}


def extract_stage_number(text: str) -> int | None:
    t = clean_spaces(text).lower().replace("ё", "е")
    m = re.search(r"(\d+)\s*(?:-?[йи])?\s*этап", t)
    if m:
        return int(m.group(1))
    m = re.search(r"этап\s*(?:№\s*)?(\d+)", t)
    if m:
        return int(m.group(1))
    for word, number in ORDINAL_STAGE.items():
        if re.search(rf"\b{word}\s+этап(?:а|у|ом)?\b", t):
            return number
    return None


def series_core(text: str) -> str:
    t = clean_spaces(text).lower().replace("ё", "е")
    if "чемпионат и первенство россии" in t or "чемпионат россии" in t and "первенств" in t or "чр и пр" in t:
        return "чпр"
    if "всероссийск" in t:
        return "вс"
    if "кубок россии" in t:
        return "кр"
    if "кубок содружества" in t:
        return "кс"
    if "академия раф" in t or "академии раф" in t:
        return "академия"
    if "серия ротакс" in t or "ротакс макс" in t or "rotax" in t:
        return "ротакс"
    return ""


def cities_compatible(a: str, b: str) -> bool:
    na, nb = normalize_key(a), normalize_key(b)
    if not na or not nb:
        return True
    if na == nb:
        return True
    if na in nb or nb in na:
        return True
    return False


def event_core(ev: dict[str, Any]) -> tuple[str, int | None]:
    text = f"{ev.get('series', '')} {ev.get('title', '')}"
    return series_core(text), extract_stage_number(text)


def find_source_conflicts(canons: list[dict[str, Any]]) -> list[str]:
    """Пары событий одной серии/этапа, которые не слиты из-за дат или места."""
    result: list[str] = []
    for i, a in enumerate(canons):
        core_a, stage_a = event_core(a)
        if not core_a or stage_a is None:
            continue
        sa = {s["source_id"] for s in a["sources"]}
        for b in canons[i + 1:]:
            core_b, stage_b = event_core(b)
            if core_a != core_b or stage_b != stage_a:
                continue
            if sa & {s["source_id"] for s in b["sources"]}:
                continue
            try:
                da = date.fromisoformat(a["date_from"])
                db = date.fromisoformat(b["date_from"])
            except ValueError:
                continue
            if abs((da - db).days) > 45:
                continue
            same_dates = (a["date_from"] == b["date_from"] and a["date_to"] == b["date_to"])
            if same_dates and cities_compatible(a["city"], b["city"]):
                continue  # должен был слиться; не считаем конфликтом
            reason = "разные даты" if not same_dates else "разные города"
            result.append(
                f"{a['date_from']}..{a['date_to']} «{a['title']}» ({a['city'] or a['location']}) "
                f"[{', '.join(sorted(sa))}] ↔ "
                f"{b['date_from']}..{b['date_to']} «{b['title']}» ({b['city'] or b['location']}) "
                f"[{', '.join(sorted({s['source_id'] for s in b['sources']}))}] — {reason}"
            )
    return result[:60]



def canonicalize(raw_events: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    # Убираем полные дубли внутри одного источника (например, SMP из /calendar и /competitions/.../calendar).
    unique: list[dict[str, Any]] = []
    seen_keys: set[tuple[str, str]] = set()
    duplicates: list[dict[str, Any]] = []
    for ev in raw_events:
        key = (ev["source_id"], ev["external_key"])
        if key in seen_keys:
            duplicates.append({"source_id": ev["source_id"], "external_key": ev["external_key"], "title": ev["title"]})
            continue
        seen_keys.add(key)
        unique.append(ev)

    ordered = sorted(unique, key=lambda e: SOURCES.get(e["source_id"], {}).get("priority", 99))
    canons: list[dict[str, Any]] = []

    def new_canonical(ev: dict[str, Any]) -> dict[str, Any]:
        c = {
            "title": ev["title"],
            "series": ev["series"],
            "discipline": ev["discipline"],
            "date_from": ev["date_from"],
            "date_to": ev["date_to"],
            "city": ev["city"],
            "region": ev["region"],
            "track": ev["track"],
            "location": ev["location"],
            "classes": list(ev.get("classes") or []),
            "organizer": ev["organizer"],
            "status": ev["status"],
            "stage": ev["stage"],
            "event_type": ev["event_type"],
            "is_official": bool(ev["is_official"]),
            "source_url": ev["source_url"],
            "notes": list(dict.fromkeys(ev.get("notes") or [])),
            "attachments": list(ev.get("attachments") or []),
            "sources": [
                {
                    "source_id": ev["source_id"],
                    "source_name": SOURCES.get(ev["source_id"], {}).get("name", ev["source_id"]),
                    "source_url": ev["source_url"],
                    "external_key": ev["external_key"],
                    "priority": SOURCES.get(ev["source_id"], {}).get("priority", 99),
                }
            ],
            "conflicts": [],
        }
        return c

    def merge_into(c: dict[str, Any], ev: dict[str, Any]) -> None:
        for field in ("series", "city", "region", "track", "location", "organizer", "stage", "source_url"):
            if not c.get(field) and ev.get(field):
                c[field] = ev[field]
        for cls in ev.get("classes") or []:
            if cls not in c["classes"]:
                c["classes"].append(cls)
        for note in ev.get("notes") or []:
            if note and note not in c["notes"]:
                c["notes"].append(note)
        for att in ev.get("attachments") or []:
            if att not in c["attachments"]:
                c["attachments"].append(att)
        if ev["status"] != c["status"]:
            c["conflicts"].append(
                f"Статус: {ev['source_id']}={ev['status']}, у основного источника={c['status']}"
            )
        if bool(ev["is_official"]) != bool(c["is_official"]):
            c["conflicts"].append(f"Официальность: {ev['source_id']}={ev['is_official']}")
        c["sources"].append(
            {
                "source_id": ev["source_id"],
                "source_name": SOURCES.get(ev["source_id"], {}).get("name", ev["source_id"]),
                "source_url": ev["source_url"],
                "external_key": ev["external_key"],
                "priority": SOURCES.get(ev["source_id"], {}).get("priority", 99),
            }
        )

    def find_match(ev: dict[str, Any]) -> dict[str, Any] | None:
        best = None
        best_ratio = 0.0
        title_norm = normalize_key(ev["title"])
        city_norm = normalize_key(ev["city"])
        core_ev, stage_ev = event_core(ev)
        for c in canons:
            if c["date_from"] != ev["date_from"] or c["date_to"] != ev["date_to"]:
                continue
            if not cities_compatible(c["city"], ev["city"]):
                continue
            ratio = difflib.SequenceMatcher(None, title_norm, normalize_key(c["title"])).ratio()
            core_c, stage_c = event_core(c)
            stage_ok = (
                stage_ev is None or stage_c is None or stage_ev == stage_c
            )
            if core_ev and core_ev == core_c and stage_ok:
                # Одна и та же серия/этап в один и тот же день в одном городе,
                # даже если источники называют её развёрнуто или сокращённо.
                return c
            threshold = 0.86 if (city_norm or normalize_key(c["city"])) else 0.92
            if ratio >= threshold and ratio > best_ratio:
                best = c
                best_ratio = ratio
        return best

    for ev in ordered:
        match = find_match(ev)
        if match:
            merge_into(match, ev)
        else:
            canons.append(new_canonical(ev))

    # Стабильная нумерация и сортировка по дате.
    canons.sort(key=lambda x: (x["date_from"], x["date_to"], x["title"]))
    for idx, c in enumerate(canons, 1):
        c["id"] = idx
    return canons, duplicates


# ---------------------------------------------------------------------------
# Выгрузка результатов
# ---------------------------------------------------------------------------


def write_json(canons: list[dict[str, Any]], raw_events: list[dict[str, Any]], runs: list[dict[str, Any]], snapshots: list[dict[str, Any]]) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    payload = {
        "generated_at": NOW.isoformat(timespec="seconds"),
        "source": "gripline.ru / karting_calendar",
        "count": len(canons),
        "official_count": sum(1 for e in canons if e["is_official"]),
        "events": canons,
        "runs": runs,
        "snapshots": snapshots,
    }
    (DATA_DIR / "events.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8"
    )
    (DATA_DIR / "raw_events.json").write_text(
        json.dumps(raw_events, ensure_ascii=False, indent=2, default=str), encoding="utf-8"
    )


def write_csv(canons: list[dict[str, Any]]) -> None:
    fields = [
        "id", "title", "series", "discipline", "date_from", "date_to",
        "city", "region", "track", "location", "classes", "organizer",
        "status", "stage", "event_type", "is_official", "source_names",
        "source_url", "notes",
    ]
    with (DATA_DIR / "events.csv").open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields, delimiter=";")
        writer.writeheader()
        for e in canons:
            writer.writerow(
                {
                    "id": e["id"],
                    "title": e["title"],
                    "series": e["series"],
                    "discipline": e["discipline"],
                    "date_from": e["date_from"],
                    "date_to": e["date_to"],
                    "city": e["city"],
                    "region": e["region"],
                    "track": e["track"],
                    "location": e["location"],
                    "classes": ", ".join(e["classes"]),
                    "organizer": e["organizer"],
                    "status": e["status"],
                    "stage": e["stage"],
                    "event_type": e["event_type"],
                    "is_official": "да" if e["is_official"] else "нет",
                    "source_names": "; ".join(dict.fromkeys(s["source_name"] for s in e["sources"])),
                    "source_url": e["source_url"],
                    "notes": " | ".join(e["notes"]),
                }
            )


def _ics_escape(value: str) -> str:
    value = (value or "").replace("\\", "\\\\")
    value = value.replace("\r\n", "\\n").replace("\n", "\\n")
    value = value.replace(";", "\\;").replace(",", "\\,")
    return value


def _ics_fold(line: str) -> str:
    # RFC 5545: строки не длиннее 75 октетов. Простая аккуратная переноска.
    encoded = line.encode("utf-8")
    if len(encoded) <= 75:
        return line
    out = []
    chunk = ""
    for ch in line:
        if len((chunk + ch).encode("utf-8")) > 73:
            out.append(chunk)
            chunk = " " + ch
        else:
            chunk += ch
    if chunk:
        out.append(chunk)
    return "\r\n".join(out)


def write_ics(canons: list[dict[str, Any]]) -> None:
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Gripline//Karting Calendar//RU",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        "X-WR-CALNAME:Картинг — календарь соревнований",
    ]
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    for e in canons:
        try:
            d_start = date.fromisoformat(e["date_from"])
            d_end_inclusive = date.fromisoformat(e["date_to"])
        except ValueError:
            continue
        d_end = d_end_inclusive + timedelta(days=1)
        uid = hashlib.sha256(
            ("|".join([e["title"], e["date_from"], e["date_to"], e["city"]])).encode("utf-8")
        ).hexdigest()[:24] + "@gripline.ru"
        location = ", ".join(p for p in [e["city"], e["track"], e["location"]] if p)
        desc_parts = []
        if e["series"]:
            desc_parts.append(f"Серия: {e['series']}")
        if e["stage"]:
            desc_parts.append(f"Этап: {e['stage']}")
        if e["classes"]:
            desc_parts.append("Классы: " + ", ".join(e["classes"]))
        if e["organizer"]:
            desc_parts.append(f"Организатор: {e['organizer']}")
        for s in e["sources"]:
            desc_parts.append(f"Источник: {s['source_name']} — {s['source_url']}")
        if e["notes"]:
            desc_parts.append("Примечания: " + " | ".join(e["notes"]))
        status = "CANCELLED" if e["status"] == "cancelled" else "CONFIRMED"
        lines.extend(
            [
                "BEGIN:VEVENT",
                f"UID:{uid}",
                f"DTSTAMP:{stamp}",
                f"DTSTART;VALUE=DATE:{d_start.strftime('%Y%m%d')}",
                f"DTEND;VALUE=DATE:{d_end.strftime('%Y%m%d')}",
                f"SUMMARY:{_ics_escape(e['title'])}",
            ]
        )
        if location:
            lines.append(f"LOCATION:{_ics_escape(location)}")
        if desc_parts:
            lines.append(f"DESCRIPTION:{_ics_escape(chr(10).join(desc_parts))}")
        lines.extend([f"STATUS:{status}", "END:VEVENT"])
    lines.append("END:VCALENDAR")
    content = "\r\n".join(_ics_fold(line) for line in lines) + "\r\n"
    (DATA_DIR / "events.ics").write_text(content, encoding="utf-8", newline="")


def write_sqlite(
    canons: list[dict[str, Any]],
    snapshots: list[dict[str, Any]],
    runs: list[dict[str, Any]],
) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    db_path = DATA_DIR / "calendar.sqlite3"
    if db_path.exists():
        db_path.unlink()
    conn = sqlite3.connect(db_path)
    cur = conn.cursor()
    cur.executescript(
        """
        CREATE TABLE sources (
            id TEXT PRIMARY KEY,
            name TEXT, url TEXT, type TEXT, priority INTEGER,
            attribution TEXT, robots_note TEXT,
            status TEXT, events_count INTEGER, error TEXT, last_fetched_at TEXT
        );
        CREATE TABLE events (
            id INTEGER PRIMARY KEY,
            title TEXT, series TEXT, discipline TEXT,
            date_from TEXT, date_to TEXT,
            city TEXT, region TEXT, track TEXT, location TEXT,
            classes TEXT, organizer TEXT, status TEXT, stage TEXT,
            event_type TEXT, is_official INTEGER,
            source_url TEXT, notes TEXT, conflicts TEXT
        );
        CREATE TABLE event_sources (
            event_id INTEGER, source_id TEXT, source_name TEXT,
            source_url TEXT, external_key TEXT, raw_url TEXT, fetched_at TEXT,
            UNIQUE(source_id, external_key)
        );
        CREATE TABLE raw_snapshots (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source_id TEXT, fetched_at TEXT, url TEXT,
            sha256 TEXT, content_type TEXT, path TEXT,
            bytes INTEGER, original_bytes INTEGER, gz INTEGER
        );
        CREATE TABLE source_runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source_id TEXT, started_at TEXT, finished_at TEXT,
            status TEXT, events_count INTEGER, warnings TEXT, error TEXT
        );
        """
    )
    for sid, meta in SOURCES.items():
        run = next((r for r in runs if r["source_id"] == sid), None)
        cur.execute(
            "INSERT INTO sources VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (
                sid,
                meta["name"],
                meta["url"],
                meta["type"],
                meta["priority"],
                meta.get("attribution", ""),
                meta.get("robots_note", ""),
                (run or {}).get("status", "not_run"),
                (run or {}).get("events", 0),
                (run or {}).get("error", ""),
                (run or {}).get("finished_at", ""),
            ),
        )
    for e in canons:
        cur.execute(
            """INSERT INTO events VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                e["id"], e["title"], e["series"], e["discipline"],
                e["date_from"], e["date_to"], e["city"], e["region"],
                e["track"], e["location"], json.dumps(e["classes"], ensure_ascii=False),
                e["organizer"], e["status"], e["stage"], e["event_type"],
                1 if e["is_official"] else 0, e["source_url"],
                json.dumps(e["notes"], ensure_ascii=False),
                json.dumps(e["conflicts"], ensure_ascii=False),
            ),
        )
        for s in e["sources"]:
            cur.execute(
                "INSERT OR IGNORE INTO event_sources VALUES (?,?,?,?,?,?,?)",
                (
                    e["id"], s["source_id"], s["source_name"], s["source_url"],
                    s["external_key"], s["source_url"], NOW.isoformat(timespec="seconds"),
                ),
            )
    for snap in snapshots:
        cur.execute(
            "INSERT INTO raw_snapshots (source_id, fetched_at, url, sha256, content_type, path, bytes, original_bytes, gz) VALUES (?,?,?,?,?,?,?,?,?)",
            (
                snap["source_id"], snap["fetched_at"], snap["url"], snap["sha256"],
                snap["content_type"], snap["path"], snap["bytes"], snap["original_bytes"],
                1 if snap["gz"] else 0,
            ),
        )
    for run in runs:
        cur.execute(
            "INSERT INTO source_runs (source_id, started_at, finished_at, status, events_count, warnings, error) VALUES (?,?,?,?,?,?,?)",
            (
                run["source_id"], run["started_at"], run["finished_at"], run["status"],
                run["events"], json.dumps(run["warnings"], ensure_ascii=False), run["error"],
            ),
        )
    conn.commit()
    conn.close()


def write_report(
    canons: list[dict[str, Any]],
    runs: list[dict[str, Any]],
    duplicates: list[dict[str, Any]],
    extra_notes: list[str],
    conflicts: list[str] | None = None,
) -> None:
    lines = []
    lines.append("# Календарь соревнований по картингу — отчёт сборщика")
    lines.append("")
    lines.append(f"Сформировано: **{NOW.strftime('%d.%m.%Y %H:%M')}** (время машины).")
    lines.append("")
    lines.append(f"- Канонических событий: **{len(canons)}**")
    lines.append(f"- Официальных соревнований: **{sum(1 for e in canons if e['is_official'])}**")
    lines.append(f"- Тестов/разгонов: **{sum(1 for e in canons if not e['is_official'])}**")
    lines.append(f"- Удалено дублей внутри источника: **{len(duplicates)}**")
    lines.append("")
    lines.append("## Источники")
    lines.append("")
    lines.append("| Источник | Статус | Событий | Время, с | Предупреждения |")
    lines.append("|---|---|---:|---:|---|")
    for run in runs:
        warn = "; ".join(run["warnings"][:4]) if run["warnings"] else ""
        if len(run["warnings"]) > 4:
            warn += f" … ещё {len(run['warnings']) - 4}"
        warn = warn.replace("|", "\\|")
        error = run.get("error") or ""
        lines.append(
            f"| {run['name']} | {run['status']} | {run['events']} | {run['elapsed']:.1f} | {error or warn} |"
        )
    lines.append("")
    lines.append("## Предупреждения и примечания")
    lines.append("")
    any_warn = False
    for run in runs:
        for warning in run["warnings"]:
            any_warn = True
            lines.append(f"- **{run['source_id']}**: {warning}")
        if run.get("error"):
            any_warn = True
            lines.append(f"- **{run['source_id']}**: ошибка — {run['error']}")
    for note in extra_notes:
        any_warn = True
        lines.append(f"- {note}")
    if not any_warn:
        lines.append("- Нет.")
    lines.append("")
    lines.append("## Дубли внутри одного источника (не включены повторно)")
    lines.append("")
    if duplicates:
        for dup in duplicates[:50]:
            lines.append(f"- {dup['source_id']}: {dup['title']} (`{dup['external_key']}`)")
        if len(duplicates) > 50:
            lines.append(f"- … ещё {len(duplicates) - 50}")
    else:
        lines.append("- Нет.")
    lines.append("")
    lines.append("## Расхождения между источниками (ручная проверка)")
    lines.append("")
    if conflicts:
        for item in conflicts:
            lines.append(f"- {item}")
    else:
        lines.append("- Нет.")
    lines.append("")
    lines.append("## Состав календаря по источникам (после дедупликации)")
    lines.append("")
    counts: dict[str, int] = {}
    for e in canons:
        for s in e["sources"]:
            counts[s["source_id"]] = counts.get(s["source_id"], 0) + 1
    for sid, meta in SOURCES.items():
        if counts.get(sid):
            lines.append(f"- {meta['name']}: {counts[sid]}")
    lines.append("")
    lines.append("## Атрибуция и ограничения")
    lines.append("")
    lines.append("- Для **famsrt.ru** обязательна активная ссылка на https://famsrt.ru как на первоисточник.")
    lines.append("- Для **rafkhv.ru** указывать РОО «ФАС ХК» / https://rafkhv.ru; использована вкладка «КАРТИНГ 2026» (gid=2007446987).")
    lines.append("- Для **front-wd.ru** (windows-1251), **72sport.org**, **kartingsochi.ru**, **fas-so.ru**, **fasm.su**, **autodrom-kuzbass.ru**, **prosport11.ru** сохранять `source_url` и дату снятия.")
    lines.append("- `kartingrf.ru` закрыт AntiBot.Cloud и не опрашивался; календарь РАФ берётся с `raf.su/calendars` (встроенный JSON, дисциплина «Картинг»).")
    lines.append("- `fasmo.su` — календарь МО пока заглушка «Страница в разработке».")
    lines.append("- Формула 4 из SMP Karting включена с `discipline: Формула 4` (это не картинг — при публикации можно отфильтровать).")
    lines.append("- Тесты/разгоны с fkrussia.com помечены `is_official: false`.")
    lines.append("- Кросс-источниковая дедупликация: точное совпадение дат + нечёткое сравнение названий (difflib >= 0.86 при совпадающем городе). Все ссылки-источники сохранены в `sources`.")
    lines.append("- Сырые снимки лежат в `snapshots/<source_id>/`; файлы с датой снятия и sha256.")
    lines.append("- Файлы: `data/events.json`, `data/events.csv`, `data/events.ics`, `data/calendar.sqlite3`, `data/raw_events.json`.")
    lines.append("")
    lines.append("## События по дням (кратко)")
    lines.append("")
    for e in canons:
        dates = e["date_from"] if e["date_from"] == e["date_to"] else f"{e['date_from']} — {e['date_to']}"
        status = f" [{e['status']}]" if e["status"] != "planned" else ""
        place = e["city"] or e["location"] or e["region"]
        lines.append(f"- {dates} — {e['title']}{status}" + (f" ({place})" if place else ""))
    REPORT_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")


# ---------------------------------------------------------------------------
# Точка входа
# ---------------------------------------------------------------------------


PARSERS = [
    ("raf_su", parse_raf),
    ("smpkarting", parse_smp),
    ("fkrussia", parse_fkrussia),
    ("photokarting", parse_photokarting),
    ("fasm", parse_fasm),
    ("fas_so", parse_fas_so),
    ("rafkhv", parse_rafkhv),
    ("72sport", parse_72sport),
    ("kuzbass", parse_kuzbass),
    ("front_wd", parse_front_wd),
    ("sochi", parse_sochi),
    ("famsrt", parse_famsrt),
    ("prosport11", parse_prosport11),
    ("fasmo", parse_fasmo),
]


def main() -> int:
    SNAPSHOT_DIR.mkdir(parents=True, exist_ok=True)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    collector = Collector()
    raw_events: list[dict[str, Any]] = []
    runs: list[dict[str, Any]] = []
    extra_notes: list[str] = []

    for source_id, parser in PARSERS:
        started = datetime.now()
        log(f"Сбор {source_id}…")
        try:
            events, warnings = parser(collector)
            status = "ok"
            error = ""
            raw_events.extend(events)
            log(f"  {source_id}: событий {len(events)}" + (f", предупреждений {len(warnings)}" if warnings else ""))
        except Exception as exc:  # noqa: BLE001
            status = "error"
            error = f"{type(exc).__name__}: {exc}"
            warnings = []
            events = []
            log(f"  {source_id}: ОШИБКА {error}")
        finished = datetime.now()
        runs.append(
            {
                "source_id": source_id,
                "name": SOURCES[source_id]["name"],
                "status": status,
                "events": len(events),
                "started_at": started.isoformat(timespec="seconds"),
                "finished_at": finished.isoformat(timespec="seconds"),
                "elapsed": (finished - started).total_seconds(),
                "warnings": warnings,
                "error": error,
            }
        )

    # Проверка PDF Камчатки (пункт 8.2 из karting-calendar-sources.md) — без падения при отсутствии pdfminer.
    try:
        from pdfminer.high_level import extract_text  # type: ignore

        kam_url = "https://kamgov.ru/files/6b21fc6f0f45c5.19790131.pdf"
        kam_bytes = collector.fetch("kamchatka_pdf", kam_url, ext="pdf", timeout=90)
        kam_path = SNAPSHOT_DIR / "kamchatka_pdf" / sorted(
            (SNAPSHOT_DIR / "kamchatka_pdf").glob("*.pdf")
        )[-1].name
        kam_text = extract_text(str(kam_path))
        mentions = [line.strip() for line in kam_text.splitlines() if "картинг" in line.lower()]
        if mentions:
            extra_notes.append(
                "Камчатка (kamgov.ru PDF): найдены упоминания картинга: " + "; ".join(mentions[:3])
            )
            (DATA_DIR / "kamchatka_karting.txt").write_text("\n".join(mentions), encoding="utf-8")
        else:
            extra_notes.append(
                "Камчатка (kamgov.ru PDF): текст распарсен, упоминаний «картинг» не найдено (проверка 8.2)."
            )
    except Exception as exc:  # noqa: BLE001
        extra_notes.append(f"Камчатка: PDF не проверен ({type(exc).__name__}: {exc})")

    raw_events_before_dedup = list(raw_events)
    canonicals, duplicates = canonicalize(raw_events)
    conflicts = find_source_conflicts(canonicals)
    write_json(canonicals, raw_events_before_dedup, runs, collector.snapshots)
    write_csv(canonicals)
    write_ics(canonicals)
    write_sqlite(canonicals, collector.snapshots, runs)
    write_report(canonicals, runs, duplicates, extra_notes, conflicts)

    log(
        f"Готово: событий {len(canonicals)} (официальных {sum(1 for e in canonicals if e['is_official'])}), "
        f"снимков {len(collector.snapshots)}, отчёт {REPORT_PATH.relative_to(ROOT)}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
