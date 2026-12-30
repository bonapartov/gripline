from django.urls import path

from website.setupkart import session_views

from . import views


app_name = 'accounts'

urlpatterns = [
    path('register/', views.register, name='register'),
    path('register/reader/', views.reader_register, name='reader_register'),
    path('register/reader/confirm/', views.reader_register_confirm, name='reader_register_confirm'),
    path('select-driver/', views.select_driver, name='select_driver'),
    path('login/', views.login_view, name='login'),
    path('login/choose-account/', views.choose_account, name='choose_account'),
    path('role-switch/', views.role_switch, name='role_switch'),
    path('add-role/pilot/', views.add_pilot_role, name='add_pilot_role'),
    path('logout/', views.logout_view, name='logout'),
    path('profile/', views.profile, name='profile'),
    path('profile/edit/', views.profile, {'section': 'edit'}, name='profile_edit'),
    path('profile/applications/', views.profile, {'section': 'applications'}, name='my_applications'),
    path('profile/team/', views.profile, {'section': 'team'}, name='team'),
    path('profile/documents/', views.profile, {'section': 'documents'}, name='documents'),
    path('app-sessions/', session_views.my_sessions, name='app_sessions'),
    path('app-sessions/analytics/', session_views.sessions_analytics, name='app_sessions_analytics'),
    path('app-sessions/compare/', session_views.sessions_compare, name='app_sessions_compare'),
    path('app-sessions/<str:uuid>/', session_views.session_detail, name='app_session'),
    path('app-sessions/<str:uuid>/visibility/', session_views.session_visibility, name='app_session_visibility'),
    path('api/process-claim/', views.process_claim_api, name='process_claim_api'),
    path('documents/upload/', views.upload_pilot_document, name='upload_pilot_document'),
    path('documents/<int:doc_id>/delete/', views.delete_pilot_document, name='delete_pilot_document'),
    path('documents/<int:doc_id>/file/', views.serve_pilot_document, name='serve_pilot_document'),
    path('documents/<int:doc_id>/calendar.ics', views.pilot_document_ics, name='pilot_document_ics'),
    path('telegram/connect/', views.telegram_connect, name='telegram_connect'),
    path('telegram/disconnect/', views.telegram_disconnect, name='telegram_disconnect'),
    
    # Email verification
    path('verify-email/<uidb64>/<token>/', views.verify_email, name='verify_email'),
    path('resend-verification/', views.resend_verification, name='resend_verification'),
    path('verification-sent/', views.verification_sent, name='verification_sent'),

    # Public search API (used by choose-role page and onboarding)
    path('api/drivers-search/', views.yandex_search_drivers, name='drivers_search'),
    path('api/teams-search/', views.yandex_search_teams, name='teams_search'),

    # Yandex OAuth (legacy thin wrapper → social:begin; callback handled by social_django)
    path('yandex/login/', views.yandex_login, name='yandex_login'),

    # VK ID SDK widget (OneTap) — обмен кода на токен идёт в браузере,
    # сюда попадает уже готовый access_token
    path('vk-id/widget-complete/', views.vk_id_widget_complete, name='vk_id_widget_complete'),
    path('yandex/onboarding/pilot/', views.yandex_pilot_onboarding, name='yandex_pilot_onboarding'),
    path('yandex/onboarding/team/', views.yandex_team_onboarding, name='yandex_team_onboarding'),
    path('yandex/onboarding/organizer/', views.yandex_organizer_onboarding, name='yandex_organizer_onboarding'),
    path('yandex/role-switch/', views.yandex_role_switch, name='yandex_role_switch'),
    path('yandex/search-drivers/', views.yandex_search_drivers, name='yandex_search_drivers'),
    path('yandex/search-teams/', views.yandex_search_teams, name='yandex_search_teams'),
]
