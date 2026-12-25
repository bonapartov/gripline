"""Отдача robots.txt и llms.txt из настроек Wagtail-админки."""

from django.conf import settings
from django.http import Http404
from django.http import HttpResponse
from wagtail.models import Site

from .models import SeoAdvancedSettings


DEFAULT_ROBOTS_TXT = """User-agent: *
Disallow: /admin/
Disallow: /django-admin/
Allow: /
"""

DEFAULT_LLMS_SECTIONS = (
    ("/", "Главная"),
    ("/news/", "Новости"),
    ("/matchast/", "Матчасть"),
    ("/championships/", "Чемпионаты и результаты"),
    ("/event_calendar/", "Календарь соревнований"),
    ("/top/drivers/", "Рейтинг пилотов"),
    ("/trassy/", "Трассы"),
)


def _base_url(request):
    site = Site.find_for_request(request)
    if site and site.root_url:
        return site.root_url.rstrip("/")
    base = getattr(settings, "BASE_URL", "") or ""
    if base:
        return base.rstrip("/")
    return request.build_absolute_uri("/").rstrip("/")


def _settings_safe():
    try:
        return SeoAdvancedSettings.get()
    except Exception:
        return None


def robots_txt(request):
    obj = _settings_safe()
    content = (getattr(obj, "robots_txt", "") or "").strip()
    sitemap_url = f"{_base_url(request)}/sitemap.xml"
    if not content:
        content = DEFAULT_ROBOTS_TXT.rstrip() + f"\nSitemap: {sitemap_url}\n"
    elif "sitemap:" not in content.lower():
        content = content.rstrip() + f"\n\nSitemap: {sitemap_url}\n"
    return HttpResponse(content, content_type="text/plain; charset=utf-8")


def llms_txt(request):
    obj = _settings_safe()
    if obj is not None and not obj.llms_enabled:
        raise Http404

    content = (getattr(obj, "llms_txt", "") or "").strip()
    if not content:
        site_name = getattr(obj, "site_name", "") or "Gripline"
        description = (getattr(obj, "site_description", "") or "").strip()
        base = _base_url(request)
        lines = [f"# {site_name}", ""]
        if description:
            lines += [f"> {description}", ""]
        lines += ["## Основные разделы", ""]
        for path, title in DEFAULT_LLMS_SECTIONS:
            lines.append(f"- [{title}]({base}{path})")
        lines.append("")
        content = "\n".join(lines)

    return HttpResponse(content, content_type="text/plain; charset=utf-8")


def indexnow_key_file(request, key):
    """IndexNow требует файл ключа в корне сайта: /<ключ>.txt."""
    obj = _settings_safe()
    if not obj or not obj.indexnow_key or key != obj.indexnow_key:
        raise Http404
    return HttpResponse(obj.indexnow_key, content_type="text/plain; charset=utf-8")
