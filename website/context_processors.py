"""Контекст-процессоры сайта."""

def seo_site(request):
    """Настройки SEO и признак noindex для служебных разделов.

    Таблица SeoAdvancedSettings может ещё не существовать в момент первичной
    миграции/рендера ошибки — тогда просто не добавляем переменные и сайт
    продолжает работать.
    """
    from .models import SeoAdvancedSettings

    try:
        settings_obj = SeoAdvancedSettings.get()
    except Exception:  # noqa: BLE001 — таблицы может ещё не быть при migrate
        settings_obj = None

    context = {}
    if settings_obj is not None:
        context["seo_site"] = settings_obj

    path = getattr(request, "path", "") or ""
    # Служебные и UGC-разделы не должны попадать в индекс. Не закрываем их
    # в robots.txt: noindex должен быть виден роботу, иначе URL может
    # остаться в индексе.
    if path.startswith("/accounts/") or path.startswith("/search/") or path.startswith("/ads/"):
        context["seo_noindex"] = True
    return context
