from django.urls import include
from django.urls import path
from wagtail.api.v2.router import WagtailAPIRouter
from wagtail.api.v2.views import PagesAPIViewSet

from . import views
from .api import pulse_data  # Импортируем функцию напрямую
from .feedback.public_views import feedback_csrf
from .feedback.public_views import feedback_redirect
from .feedback.public_views import web_feedback_submit
from .import_utils import import_confirm
from .import_utils import import_preview
from .legal_views import data_request_view
from .track_scheme_views import track_scheme_pdf_view
from .views import ChassisViewSet
from .views import DriverViewSet
from .views import EngineViewSet
from .views import TeamViewSet
from .views import TrackViewSet
from .views import TyreBrandViewSet
from .views import TyreTypeViewSet
from .views import TyreViewSet
from .views import chassis_track_matrix_view
from .views import compare_models_view
from .views import compare_view
from .views import drivers_api
from .views import home_top_drivers_api
from .views import top_drivers_view
from .views import weather_impact_view
from .views import weights_table_view


driver_viewset = DriverViewSet()
team_viewset = TeamViewSet()
track_viewset = TrackViewSet()
chassis_viewset = ChassisViewSet()
tyrebrand_viewset = TyreBrandViewSet()
tyretype_viewset = TyreTypeViewSet()
tyre_viewset = TyreViewSet()
engine_viewset = EngineViewSet()

# Создаем API router только для стандартных эндпоинтов
api_router = WagtailAPIRouter('wagtailapi')
api_router.register_endpoint('pages', PagesAPIViewSet)
# Не регистрируем pulse здесь, добавим отдельным путем

urlpatterns = [
    path('ads/', views.ads_list, name='ads_list'),
    path('ads/<int:ad_id>/', views.ads_detail, name='ads_detail'),
    path('ads/create/', views.ads_create, name='ads_create'),
    path('ads/<int:ad_id>/respond/', views.ads_respond, name='ads_respond'),
    path("ads/<int:ad_id>/edit/", views.ads_edit, name="ads_edit"),
    path("ads/<int:ad_id>/delete/", views.ads_delete, name="ads_delete"),
    path("ads/<int:ad_id>/responses/", views.ad_responses, name="ad_responses"),
    path("ads/<int:ad_id>/favorite/", views.ads_favorite, name="ads_favorite"),
    path("drivers/", include(driver_viewset.get_urlpatterns())),
    path("teams/", include((team_viewset.get_urlpatterns(), 'website'), namespace='team_snippet')),
    path("teams/<slug:slug>/", views.team_detail_view, name='team_detail'),
    path("tracks/<slug:slug>/scheme.pdf", track_scheme_pdf_view, name='track_scheme_pdf'),
    path("tracks/", include((track_viewset.get_urlpatterns(), 'website'), namespace='tracks')),
    path("tracks/<slug:slug>/", views.track_detail_view, name='track_detail'),
    path("chassis/", include((chassis_viewset.get_urlpatterns(), 'website'), namespace='chassis')),
    path("chassis/<slug:slug>/", views.chassis_detail_view, name='chassis_detail'),
    path("tyrebrands/", include((tyrebrand_viewset.get_urlpatterns(), 'website'), namespace='tyrebrands')),path("tyrebrands/<slug:slug>/", views.tyrebrand_detail_view, name='tyrebrand_detail'),
    path("tyretypes/", include((tyretype_viewset.get_urlpatterns(), 'website'), namespace='tyretypes')),
    path("tyretypes/<slug:slug>/", views.tyretype_detail_view, name='tyretype_detail'),
    path("tyres/", include((tyre_viewset.get_urlpatterns(), 'website'), namespace='tyres')),
    path("tyres/<slug:slug>/", views.tyre_detail_view, name='tyre_detail'),
    path("engines-list/", include((engine_viewset.get_urlpatterns(), 'website'), namespace='engines_list')),
    path("engines-list/<slug:slug>/", views.engine_detail_view, name='engine_detail'),
    path("import/preview/", import_preview, name="event_import_preview"),
    path("import/confirm/", import_confirm, name="event_import_confirm"),
    path("compare/", compare_view, name="compare"),
    path("compare-drivers/", views.compare_drivers_view, name="compare_drivers"),
    path("top/drivers/", top_drivers_view, name="top_drivers"),
    path("compare-models/", compare_models_view, name="compare_models"),
    path("weights-table/", weights_table_view, name="weights_table"),
    path("matrix/", chassis_track_matrix_view, name="chassis_track_matrix"),
    path("weather-impact/", weather_impact_view, name="weather_impact"),
    path("api/setupkart/", include("website.setupkart.urls")),
    path("drivers-api/", drivers_api, name="drivers_api"),
    path("api/home-top-drivers/", home_top_drivers_api, name="home_top_drivers_api"),
    path("legal/data-request/", data_request_view, name="data_request"),
    path("feedback/", feedback_redirect, name="feedback"),
    path("feedback/send/", web_feedback_submit, name="feedback_submit"),
    path("feedback/csrf/", feedback_csrf, name="feedback_csrf"),
    path('api/v2/', include([
        path('pages/', api_router.urls),  # Стандартный API Wagtail
        path('pulse/', pulse_data, name='pulse_api'),  # Наш кастомный эндпоинт
        path('teams-api/', views.teams_api, name='teams_api'),
        path('chassis-api/', views.chassis_api, name='chassis_api'),
        path("staff/<slug:slug>/", views.staff_detail_view, name="staff_detail"),
        path("api/staff/<int:staff_id>/", views.staff_api, name="staff_api"),
        path('api/matrix-cell/', views.matrix_cell_detail_api, name='matrix_cell_api'),
        path('lap-chart/<int:group_id>/', views.lap_chart_api, name='lap_chart_api'),
    ])),
    path("tyre-analysis/", views.tyre_analysis_view, name="tyre_analysis"),
    path("team-ratings/", views.team_ratings_view, name="team_ratings"),
]
