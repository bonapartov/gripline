from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.test import TestCase
from django.test import override_settings

from website.mail import DBConfiguredEmailBackend
from website.mail import _ProxiedSMTP
from website.mail import _ProxiedSMTP_SSL
from website.mail import admin_notify_email
from website.mail import default_from_email
from website.models import MailSettings
from website.models import VpnSettings


class DefaultFromEmailTests(TestCase):
    @override_settings(DEFAULT_FROM_EMAIL='Gripline <fallback@example.com>')
    def test_falls_back_to_settings_when_db_field_blank(self):
        self.assertEqual(default_from_email(), 'Gripline <fallback@example.com>')

    def test_uses_db_value_when_set(self):
        MailSettings.objects.create(pk=1, default_from_email='Gripline <new@example.com>')
        self.assertEqual(default_from_email(), 'Gripline <new@example.com>')


class MailSettingsValidationTests(TestCase):
    """
    Ревью нашло: use_tls+use_ssl оба True роняют DBConfiguredEmailBackend
    исключением ValueError ДО проверки кил-свитча enabled=False — то есть
    задокументированная гарантия "выключить рубильник = письма не уходят
    без исключений" в этой комбинации не выполнялась. clean() блокирует
    сохранение такой комбинации через форму ещё в админке.
    """

    def test_both_tls_and_ssl_true_rejected_by_clean(self):
        m = MailSettings(pk=1, use_tls=True, use_ssl=True)
        with self.assertRaises(ValidationError):
            m.clean()

    def test_only_tls_true_passes_clean(self):
        MailSettings(pk=1, use_tls=True, use_ssl=False).clean()

    def test_only_ssl_true_passes_clean(self):
        MailSettings(pk=1, use_tls=False, use_ssl=True).clean()


class AdminNotifyEmailTests(TestCase):
    def test_falls_back_to_hardcoded_default_when_db_field_blank(self):
        self.assertEqual(admin_notify_email(), 'gripline.ru@yandex.ru')

    def test_uses_db_value_when_set(self):
        MailSettings.objects.create(pk=1, admin_notify_email='ops@example.com')
        self.assertEqual(admin_notify_email(), 'ops@example.com')


class DBConfiguredEmailBackendTests(TestCase):
    """
    security-аудит / ТЗ gripline_tz_zaschita_pochty.md — компрометация ящика
    gripline.ru@yandex.ru. Кил-свитч (enabled=False) — единственная защита,
    которая должна работать мгновенно без деплоя, поэтому покрыта явно.
    """

    def test_enabled_false_drops_messages_without_sending(self):
        MailSettings.objects.create(pk=1, enabled=False)
        backend = DBConfiguredEmailBackend()
        sent = backend.send_messages(['не важно, до open() не дойдёт'])
        self.assertEqual(sent, 0)

    @override_settings(EMAIL_HOST_USER='fallback-user', EMAIL_HOST_PASSWORD='fallback-pass')
    def test_blank_db_credentials_fall_back_to_settings(self):
        # host/port/tls/ssl/timeout не поддерживают fallback — DB-авторитетны
        # всегда (не секреты, см. MailSettings docstring). Fallback есть только
        # у host_user/host_password/default_from_email (секреты/адрес).
        MailSettings.objects.create(pk=1, host_user='', host_password='', default_from_email='')
        backend = DBConfiguredEmailBackend()
        self.assertEqual(backend.username, 'fallback-user')
        self.assertEqual(backend.password, 'fallback-pass')

    def test_db_credentials_override_settings_when_set(self):
        MailSettings.objects.create(
            pk=1,
            host='smtp.example.com',
            port=2525,
            host_user='db-user@example.com',
            host_password='db-secret',
            use_tls=False,
            use_ssl=True,
        )
        backend = DBConfiguredEmailBackend()
        self.assertEqual(backend.host, 'smtp.example.com')
        self.assertEqual(backend.port, 2525)
        self.assertEqual(backend.username, 'db-user@example.com')
        self.assertEqual(backend.password, 'db-secret')
        self.assertFalse(backend.use_tls)
        self.assertTrue(backend.use_ssl)

    @override_settings(
        EMAIL_BACKEND='website.mail.DBConfiguredEmailBackend',
        EMAIL_HOST_USER='stale-user', EMAIL_HOST_PASSWORD='stale-pass',
    )
    def test_send_mail_explicit_none_credentials_use_db_values(self):
        # django.core.mail.send_mail() зовёт get_connection(username=None,
        # password=None) — раньше это пробивало DB-пароль и уходило на env.
        from django.core.mail import get_connection
        MailSettings.objects.create(pk=1, host_user='db-user@example.com', host_password='db-secret')
        conn = get_connection(username=None, password=None, fail_silently=False)
        self.assertEqual(conn.username, 'db-user@example.com')
        self.assertEqual(conn.password, 'db-secret')

    def test_explicit_credentials_still_override_db(self):
        MailSettings.objects.create(pk=1, host_user='db-user@example.com', host_password='db-secret')
        backend = DBConfiguredEmailBackend(username='explicit', password='explicit-pass')
        self.assertEqual(backend.username, 'explicit')
        self.assertEqual(backend.password, 'explicit-pass')

    def test_singleton_row_created_on_demand_with_safe_defaults(self):
        self.assertEqual(MailSettings.objects.count(), 0)
        backend = DBConfiguredEmailBackend()
        self.assertEqual(MailSettings.objects.count(), 1)
        self.assertTrue(backend._mail_enabled)

    def test_connection_class_picks_proxied_smtp_variant_by_use_ssl(self):
        MailSettings.objects.create(pk=1, use_tls=True, use_ssl=False)
        self.assertIs(DBConfiguredEmailBackend().connection_class, _ProxiedSMTP)

        MailSettings.objects.filter(pk=1).update(use_tls=False, use_ssl=True)
        self.assertIs(DBConfiguredEmailBackend().connection_class, _ProxiedSMTP_SSL)


class ProxiedSmtpSocketTests(TestCase):
    """
    website/mail.py::_ProxiedSMTP(_SSL) — изначально подозревали блокировку
    сети хостинга (тот же DPI-паттерн, что у api.telegram.org), завели
    маршрутизацию через SOCKS5. Диагностика 22.09.2026 показала: блокирован
    именно SMTP submission у провайдера, прокси не помогает — поэтому
    use_proxy по умолчанию ВЫКЛЮЧЕН (прямое соединение — дефолт), тумблер
    оставлен в админке на будущее. Адрес прокси — централизованно в
    VpnSettings (раздел «VPN»), не дублируется в MailSettings. Покрываем
    оба состояния явно.
    """

    def test_use_proxy_false_by_default_falls_back_to_direct_connect(self):
        MailSettings.objects.create(pk=1)  # use_proxy=False по умолчанию
        with patch('smtplib.SMTP._get_socket') as mocked:
            mocked.return_value = 'direct-socket'
            sock = _ProxiedSMTP()._get_socket('smtp.example.com', 587, 5)
        self.assertEqual(sock, 'direct-socket')
        mocked.assert_called_once_with('smtp.example.com', 587, 5)

    @override_settings(TELEGRAM_PROXY_URL='socks5h://127.0.0.1:10808')
    def test_use_proxy_true_without_db_override_falls_back_to_env_var(self):
        MailSettings.objects.create(pk=1, use_proxy=True)
        VpnSettings.objects.create(pk=1, proxy_url='')
        with patch('website.mail.socks.create_connection') as mocked:
            mocked.return_value = 'socks-socket'
            sock = _ProxiedSMTP()._get_socket('smtp.example.com', 587, 5)
        self.assertEqual(sock, 'socks-socket')
        _, kwargs = mocked.call_args
        self.assertEqual(mocked.call_args[0][0], ('smtp.example.com', 587))
        self.assertEqual(kwargs['proxy_addr'], '127.0.0.1')
        self.assertEqual(kwargs['proxy_port'], 10808)

    def test_use_proxy_true_with_vpn_settings_url(self):
        MailSettings.objects.create(pk=1, use_proxy=True)
        VpnSettings.objects.create(pk=1, proxy_url='socks5h://10.0.0.5:1080')
        with patch('website.mail.socks.create_connection') as mocked:
            mocked.return_value = 'socks-socket'
            _ProxiedSMTP()._get_socket('smtp.example.com', 587, 5)
        _, kwargs = mocked.call_args
        self.assertEqual(kwargs['proxy_addr'], '10.0.0.5')
        self.assertEqual(kwargs['proxy_port'], 1080)

    @override_settings(TELEGRAM_PROXY_URL=None)
    def test_use_proxy_true_but_no_url_anywhere_falls_back_to_direct(self):
        MailSettings.objects.create(pk=1, use_proxy=True)
        VpnSettings.objects.create(pk=1, proxy_url='')
        with patch('smtplib.SMTP._get_socket') as mocked:
            mocked.return_value = 'direct-socket'
            sock = _ProxiedSMTP()._get_socket('smtp.example.com', 587, 5)
        self.assertEqual(sock, 'direct-socket')


class VpnSettingsTests(TestCase):
    @override_settings(TELEGRAM_PROXY_URL='socks5h://127.0.0.1:10808')
    def test_effective_url_falls_back_to_env_var_when_blank(self):
        vpn = VpnSettings.objects.create(pk=1, proxy_url='')
        self.assertEqual(vpn.effective_url(), 'socks5h://127.0.0.1:10808')

    def test_effective_url_uses_db_value_when_set(self):
        vpn = VpnSettings.objects.create(pk=1, proxy_url='socks5h://10.0.0.5:1080')
        self.assertEqual(vpn.effective_url(), 'socks5h://10.0.0.5:1080')


class TelegramUseVpnTests(TestCase):
    """website/telegram.py::send_to_telegram — прокси теперь под галочкой
    TelegramSettings.use_vpn (по умолчанию включена — повторяет прежнее
    всегда-на поведение), адрес — из VpnSettings, не settings.TELEGRAM_PROXY_URL
    напрямую."""

    def test_use_vpn_defaults_to_true(self):
        from website.models import TelegramSettings
        self.assertTrue(TelegramSettings.get().use_vpn)
