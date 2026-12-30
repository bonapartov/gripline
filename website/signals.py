import logging

from django.db.models.signals import post_delete
from django.db.models.signals import post_save
from django.dispatch import receiver
from django.utils import timezone
from wagtail.signals import page_published

from .models import RaceResult
from .models import TeamMembership


logger = logging.getLogger(__name__)

@receiver(post_save, sender=RaceResult)
def create_team_membership(sender, instance, created, **kwargs):
    """Результат пилота за команду подтверждает его членство в этой команде.

    Решение владельца 15.11.2026: результат — достаточное основание, отдельное
    приглашение или ручное подтверждение не требуется. Сигнал также возвращает
    в состав ранее исключённого пилота, если он снова стартовал за команду.
    """
    if not (instance.team_id and instance.driver_id):
        return

    membership = (TeamMembership.objects
                  .filter(driver_id=instance.driver_id, team_id=instance.team_id)
                  .order_by('-is_active', '-joined_at')
                  .first())
    now = timezone.now()
    if membership is None:
        membership = TeamMembership(
            driver_id=instance.driver_id,
            team_id=instance.team_id,
            is_active=True,
        )

    was_active = membership.is_active
    had_left_at = membership.left_at is not None
    membership.is_active = True
    membership.left_at = None
    needs_save = membership.pk is None or not was_active or had_left_at
    if not was_active or membership.confirmed_at is None:
        membership.confirmed_at = now
        membership.confirmed_by = None
        membership.confirmation_source = 'result'
        membership.confirmation_note = 'Подтверждено результатом пилота за команду'
        needs_save = True
    if needs_save:
        membership.save()
    if not was_active or created:
        logger.info('Членство подтверждено результатом: %s → %s',
                    instance.driver.full_name, instance.team.name)


@receiver(post_save, sender=RaceResult)
@receiver(post_delete, sender=RaceResult)
def mark_analytics_caches_dirty(sender, instance, **kwargs):
    """Любое изменение результата делает материализованные кэши аналитики устаревшими."""
    from .services.analytics_caches import mark_caches_dirty
    mark_caches_dirty()

# ── Футер из админки ─────────────────────────────────────────────────────────
# Футер сайта — сниппет CodeRed «Footers» (templates/coderedcms/snippets/footer.html).
# wagtailcache держит готовые страницы целиком, а правка сниппета его не сбрасывает —
# без этого изменения в админке не были бы видны посетителям до истечения срока кэша.
def _clear_page_cache(**kwargs):
    try:
        from wagtailcache.cache import clear_cache
        clear_cache()
    except Exception:  # кэш — удобство, а не причина ронять сохранение в админке
        logger.exception('footer: не удалось сбросить wagtailcache')


def _connect_footer_cache_signals():
    from coderedcms.models import Footer
    from coderedcms.models import FooterOrderable
    from django.db.models.signals import post_delete
    for model in (Footer, FooterOrderable):
        post_save.connect(_clear_page_cache, sender=model, dispatch_uid=f'footer_cache_save_{model.__name__}')
        post_delete.connect(_clear_page_cache, sender=model, dispatch_uid=f'footer_cache_del_{model.__name__}')


_connect_footer_cache_signals()


def _connect_seo_cache_signals():
    """Правка SEO-настроек (robots.txt, llms.txt, верификации) должна сразу
    сбрасывать wagtailcache — иначе старые ответы живут до истечения TTL."""
    from django.db.models.signals import post_delete

    from .models import SeoAdvancedSettings
    post_save.connect(_clear_page_cache, sender=SeoAdvancedSettings, dispatch_uid='seo_cache_save')
    post_delete.connect(_clear_page_cache, sender=SeoAdvancedSettings, dispatch_uid='seo_cache_del')


_connect_seo_cache_signals()


def _clear_subscription_cache(**kwargs):
    """Настройки подписки/акции/текстов пейволла попадают в готовые страницы
    статей (wagtailcache) — при правке в админке старый кэш надо сбросить,
    иначе аноним видит старую цену/скидку до истечения TTL."""
    try:
        from wagtailcache.cache import clear_cache
        clear_cache()
    except Exception:  # noqa: BLE001 — кэш не причина ронять сохранение в админке
        logger.exception('subscriptions: не удалось сбросить wagtailcache')


def _connect_subscription_cache_signals():
    from .models import PaywallOfferSettings
    from .models import SubscriptionPromoSettings
    from .models import SubscriptionSettings
    for model in (SubscriptionSettings, SubscriptionPromoSettings, PaywallOfferSettings):
        post_save.connect(
            _clear_subscription_cache,
            sender=model,
            dispatch_uid=f'subscription_cache_save_{model.__name__}',
        )
        post_delete.connect(
            _clear_subscription_cache,
            sender=model,
            dispatch_uid=f'subscription_cache_del_{model.__name__}',
        )


_connect_subscription_cache_signals()


def _purge_track_page(sender, instance, **kwargs):
    """Страница трассы и её PDF-схема закэшированы wagtailcache по адресу — после правки трассы
    (поля в админке или схема из редактора) сбросить все варианты (?class=…, scheme.pdf)."""
    if not instance.slug:
        return
    import re

    from wagtailcache.cache import clear_cache
    try:
        clear_cache([r'^https?://[^/]+' + re.escape(instance.get_absolute_url()) + r'.*$'])
    except Exception:
        logger.warning("Не удалось сбросить кэш страницы трассы %s", instance.slug, exc_info=True)


def _purge_all_track_pages(sender, **kwargs):
    """Общие настройки страницы трассы (размер карта в 3D) — сбросить кэш всех /tracks/…."""
    from wagtailcache.cache import clear_cache
    try:
        clear_cache([r'^https?://[^/]+/tracks/.*$'])
    except Exception:
        logger.warning("Не удалось сбросить кэш страниц трасс", exc_info=True)


def _connect_track_cache_signal():
    from .models import Track
    from .models import TrackPageSettings
    post_save.connect(_purge_track_page, sender=Track, dispatch_uid='purge_track_page')
    post_save.connect(_purge_all_track_pages, sender=TrackPageSettings, dispatch_uid='purge_all_track_pages')


_connect_track_cache_signal()


# ── Кэш Пульса (/api/v2/pulse/) ──────────────────────────────────────────────
# Организатор скрывает/публикует этап флагом Stage.is_published в ЛК — Wagtail-
# страница при этом не публикуется, общий кэш не сбрасывается, а Пульс по этому
# флагу прячет этапы. Публикацию страниц в админке покрывает CodeRed (чистит весь кэш).
def _clear_pulse_cache(**kwargs):
    from .api import clear_pulse_cache
    try:
        clear_pulse_cache()
    except Exception:
        logger.warning("Не удалось сбросить кэш Пульса", exc_info=True)


def _connect_pulse_cache_signal():
    from django.db.models.signals import post_delete

    from organizers.models import Stage as OrgStage
    post_save.connect(_clear_pulse_cache, sender=OrgStage, dispatch_uid='pulse_cache_orgstage_save')
    post_delete.connect(_clear_pulse_cache, sender=OrgStage, dispatch_uid='pulse_cache_orgstage_del')


_connect_pulse_cache_signal()


# ── IndexNow ──────────────────────────────────────────────────────────────────


@receiver(page_published)
def notify_indexnow_page_published(sender, instance, **kwargs):
    """Публикация/обновление Wagtail-страницы — сообщить Яндексу через IndexNow."""
    try:
        url = instance.get_full_url()
        if not url:
            return
        from .indexnow import send_indexnow_urls
        send_indexnow_urls([url])
    except Exception:
        logger.warning('IndexNow: ошибка сигнала page_published', exc_info=True)
