from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.contrib.auth import views as auth_views
from django.http import HttpResponse
from django.http import JsonResponse
from django.urls import include
from django.urls import path
from django.urls import re_path
from django.urls import reverse_lazy
from django.utils.html import format_html
from django.views.generic import RedirectView
from wagtail.contrib.sitemaps import Sitemap as WagtailPagesSitemap
from wagtail.contrib.sitemaps.views import sitemap as wagtail_sitemap_view

from accounts.views import VerifyingPasswordResetConfirmView
from accounts.views import vk_id_redirect_landing
from demo.views import choose_role
from website.csp_views import csp_report
from website.models import Chassis
from website.models import Driver
from website.models import RaceResult
from website.models import SeoAdvancedSettings
from website.models import Track
from website.seo_views import indexnow_key_file
from website.seo_views import llms_txt
from website.seo_views import robots_txt
from website.sitemaps import DriverSitemap
from website.sitemaps import TeamSitemap
from website.views import rating_stats_api
from website.views import staff_api
from website.views import staff_detail_view


# Файл-верификация владения сайтом для Дзена (Управление → Новости → Экспорт).
# Значение редактируется в админке (SEO → Настройки), а не захардкожено.
def zen_verification(request):
    try:
        code = SeoAdvancedSettings.get().verification_zen
    except Exception:
        code = ''
    if not code:
        return HttpResponse(status=404)
    return HttpResponse(
        format_html('<meta name="zen-verification" content="{}" />', code),
        content_type='text/html',
    )

# Функция для API статистики
def stats_api(request):
    data = {
        'pilots': Driver.objects.filter(live=True).count(),
        'chassis': Chassis.objects.filter(live=True).count(),
        'races': RaceResult.objects.values('group__page').distinct().count(),
        'tracks': Track.objects.filter(live=True).count(),
    }
    return JsonResponse(data)
    
urlpatterns = [
    path('zen_Ck2NiV5T63yRxmLSNqnNsWPNbojROLVv8LdeR5ocYvyoHGlfNrKthzlo6FVlTRpN.html', zen_verification, name='zen_verification'),

    # robots.txt и llms.txt отдаются из настроек админки (SEO → Настройки).
    # Перехватываем ДО coderedcms.urls, где есть свой robots.txt из шаблона.
    path('robots.txt', robots_txt, name='robots_txt'),
    path('llms.txt', llms_txt, name='llms_txt'),
    # Файл ключа IndexNow: /<key>.txt (отдаётся только при совпадении с настройкой)
    path('<str:key>.txt', indexnow_key_file, name='indexnow_key_file'),

    # Перехват redirectUrl VK ID SDK ДО social_django — обмен code на
    # access_token для «узнанной» VK-сессии довершается в браузере,
    # а не через классический server-side complete-view python-social-auth.
    path('auth/complete/vk-id/', vk_id_redirect_landing, name='vk_id_redirect_landing'),
    path('auth/', include('social_django.urls', namespace='social')),
    path('csp-report/', csp_report, name='csp_report'),
    path('api/stats/', stats_api, name='stats_api'),
    path('api/rating-stats/', rating_stats_api, name='rating_stats_api'),
    path('organizers/', include('organizers.urls')),
    path('applications/', include('applications.urls')),
    path('demo/', include('demo.urls')),
    path('choose-role/', choose_role, name='choose_role'),
    path("django-admin/", admin.site.urls),

    # accounts URLS - САМЫЕ ПЕРВЫЕ, ДО ВСЕГО
    path('accounts/', include('accounts.urls')),

    # ВАЖНО: Используем СТРОКИ в include, чтобы избежать ранней загрузки
    path("admin/", include("coderedcms.admin_urls")),

    path('teams/', include('teams.urls')),
    # Развесовка убрана с сайта 17.10.2026 (есть в приложении GripLine SetupKart) — старые
    # ссылки и установленные ярлыки ведут на главную.
    re_path(r'^balance(?:/.*)?$', RedirectView.as_view(url='/', permanent=True)),

    # API пути
    path('api/staff/<int:staff_id>/', staff_api, name='staff_api'),

    # СТРАНИЦЫ СОТРУДНИКОВ - прямой путь
    path('staff/<slug:slug>/', staff_detail_view, name='staff_detail'),

    # Подключаем маршруты через строку
    path("", include("website.urls")),

    path("docs/", include("wagtail.documents.urls")),
    path("search/", include("coderedcms.search_urls")),
    path('accounts/password-reset/', auth_views.PasswordResetView.as_view(
        email_template_name='registration/password_reset_email.txt',
        html_email_template_name='registration/password_reset_email.html',
        subject_template_name='registration/password_reset_subject.txt',
        extra_email_context={'expiry_minutes': settings.PASSWORD_RESET_TIMEOUT // 60},
    ), name='password_reset'),
    path('accounts/password-reset/done/', auth_views.PasswordResetDoneView.as_view(), name='password_reset_done'),
    path('accounts/password-reset/<uidb64>/<token>/', VerifyingPasswordResetConfirmView.as_view(
        post_reset_login=True,
        # Бэкендов несколько (axes, Yandex, VK, пароль) — без явного бэкенда автовход после
        # сброса падал 500 (пароль при этом уже сменён).
        post_reset_login_backend='django.contrib.auth.backends.ModelBackend',
        success_url=reverse_lazy('accounts:profile'),
    ), name='password_reset_confirm'),
    path('accounts/password-reset/complete/', auth_views.PasswordResetCompleteView.as_view(), name='password_reset_complete'),

    # Перехватываем sitemap.xml ДО coderedcms.urls: там тот же путь без параметра sitemaps=,
    # и в карту попадают только Wagtail-страницы. Пилоты и команды — Django-модели.
    path("sitemap.xml", wagtail_sitemap_view, {
        "sitemaps": {"pages": WagtailPagesSitemap, "drivers": DriverSitemap, "teams": TeamSitemap},
    }, name="sitemap"),

    path("", include("coderedcms.urls")),  # Wagtail в самом конце
]

if settings.DEBUG:
    urlpatterns += static(settings.STATIC_URL, document_root=settings.STATIC_ROOT)
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
