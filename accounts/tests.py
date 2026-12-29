import json
import shutil
import tempfile

from django.contrib.auth import authenticate
from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from django.test import RequestFactory
from django.test import TestCase
from django.test import override_settings
from django.urls import reverse
from wagtail.models import Locale
from wagtail.models import Page
from wagtail.models import Site

from website.models import Driver

from .models import DriverClaim
from .models import PilotDocument


class ServePilotDocumentTests(TestCase):
    """
    serve_pilot_document (accounts/views.py) — регресс на находку
    security-аудита (коммит 16d0b90): шаблон профиля и AJAX-ответ загрузки
    раньше ссылались прямо на doc.file.url — публичный /media/ путь, который
    nginx отдавал БЕЗ проверки прав, а Django не рандомизирует имя файла на
    первой загрузке. Теперь единственный путь к файлу — эта вьюха с
    проверкой владельца.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._media_root = tempfile.mkdtemp()
        cls._override = override_settings(MEDIA_ROOT=cls._media_root)
        cls._override.enable()

    @classmethod
    def tearDownClass(cls):
        cls._override.disable()
        shutil.rmtree(cls._media_root, ignore_errors=True)
        super().tearDownClass()

    def setUp(self):
        self.owner = User.objects.create_user(username="docowner", email="docowner@example.com", password="x")
        self.stranger = User.objects.create_user(username="docstranger", email="docstranger@example.com", password="x")
        # UserProfile создаётся сигналом accounts.signals.create_user_profile
        # при сохранении User — создавать вручную повторно нельзя (OneToOne).
        self.doc = PilotDocument.objects.create(
            profile=self.owner.profile, name="Паспорт",
            file=SimpleUploadedFile("passport.jpg", b"fake-passport-bytes"),
        )

    def _url(self):
        return f"/accounts/documents/{self.doc.id}/file/"

    def test_anonymous_redirected_to_login(self):
        resp = self.client.get(self._url())
        self.assertEqual(resp.status_code, 302)

    def test_owner_can_download(self):
        self.client.force_login(self.owner)
        resp = self.client.get(self._url())
        self.assertEqual(resp.status_code, 200)

    def test_served_as_attachment_not_inline(self):
        # as_attachment=True — иначе браузер рендерит файл inline на origin
        # gripline.ru по Content-Type, угаданному из имени файла: пилот мог
        # бы назвать документ evil.html со скриптом внутри (см. коммит
        # security-аудита). Регресс именно на это, не на скачивание как таковое.
        self.client.force_login(self.owner)
        resp = self.client.get(self._url())
        self.assertIn("attachment", resp.headers.get("Content-Disposition", ""))

    def test_stranger_gets_404_not_the_file(self):
        self.client.force_login(self.stranger)
        resp = self.client.get(self._url())
        self.assertEqual(resp.status_code, 404)


class ProcessClaimCsrfTests(TestCase):
    """
    process_claim_api (accounts/views.py) — @csrf_exempt был снят
    security-аудитом (коммит 16d0b90): вьюха меняет состояние (одобряет/
    отклоняет заявку пилота) и раньше принимала POST без CSRF-токена вообще.
    Шаблон driver_claim_admin_page.html уже отправляет X-CSRFToken, так что
    снятие exempt не требовало правок фронтенда.
    """

    def setUp(self):
        self.staff_user = User.objects.create_user(
            username="staffcsrf", email="staffcsrf@example.com", password="x", is_staff=True,
        )

    def test_post_without_csrf_token_is_rejected(self):
        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.staff_user)
        resp = csrf_client.post(
            "/accounts/api/process-claim/",
            data=json.dumps({"claim_id": 1, "action": "reject"}),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 403)


class AxesLockoutTests(TestCase):
    """
    django-axes (security-аудит, п.4 приоритетного списка) — rate-limit на
    login-формы. accounts/views.py::login_view не использует Django
    AuthenticationForm/LoginView, а вызывает authenticate() напрямую — но это
    не требует отдельной интеграции: django.contrib.auth.authenticate() сам
    шлёт сигнал user_login_failed при любом провале (включая PermissionDenied
    от AxesBackend), независимо от вызывающей вьюхи. Блокировка — по паре
    (username, ip_address) (AXES_LOCKOUT_PARAMETERS), не по одному IP, иначе
    один атакующий за тем же NAT/прокси блокировал бы всех.
    """

    def setUp(self):
        self.email = "axesuser@example.com"
        self.password = "CorrectHorseBattery9!"
        self.user = User.objects.create_user(
            username=self.email, email=self.email, password=self.password, is_active=True,
        )

    def _authenticate(self, password, remote_addr="203.0.113.10"):
        """
        Прямой вызов django.contrib.auth.authenticate() через RequestFactory —
        то же самое, что делает login_view изнутри, но без похода через полный
        HTTP-цикл. AxesMiddleware вызывает get_response() ДО того, как решает,
        подменять ли ответ — то есть даже заблокированный axes запрос сначала
        полностью отрабатывает вьюху, включая render(request,
        'accounts/login.html') при неверных данных. Тестовая БД
        (--no-migrations, как во всём проекте, см. teams/tests.py) не содержит
        Wagtail Site/LayoutSettings, и это падает независимо от axes — что
        сделало бы HTTP-тест неотличимым по причине падения (неверный пароль
        vs блокировка). Здесь же проверяется именно то, за что отвечает axes:
        сам authenticate() — без захода в шаблоны вообще.
        """
        request = RequestFactory().post("/accounts/login/", REMOTE_ADDR=remote_addr)
        request.session = self.client.session
        return authenticate(request, username=self.email, password=password)

    def test_locks_out_after_failure_limit_from_same_ip(self):
        from django.conf import settings

        for _ in range(settings.AXES_FAILURE_LIMIT):
            self.assertIsNone(self._authenticate("wrong-password"))

        # Лимит исчерпан — даже ПРАВИЛЬНЫЙ пароль с того же IP не пускает.
        self.assertIsNone(self._authenticate(self.password))

    def test_does_not_lock_out_same_username_from_different_ip(self):
        from django.conf import settings

        for _ in range(settings.AXES_FAILURE_LIMIT):
            self._authenticate("wrong-password", remote_addr="203.0.113.10")

        # Тот же пользователь, но с другого IP — блокировка per (username, ip),
        # не глобальная по username, поэтому вход разрешён.
        user = self._authenticate(self.password, remote_addr="198.51.100.20")
        self.assertEqual(user, self.user)


class PilotCabinetTests(TestCase):
    def setUp(self):
        Locale.objects.get_or_create(language_code='ru')
        root = Page.get_first_root_node() or Page.add_root(title='Root', slug='root')
        Site.objects.get_or_create(hostname='testserver', defaults={
            'root_page': root, 'is_default_site': True,
        })
        self.user = User.objects.create_user(
            username='pilotcab', email='pilotcab@example.com', password='pw')
        self.driver = Driver.objects.create(
            first_name='Анна', last_name='Иванова', slug='anna-ivanova', live=True)
        DriverClaim.objects.create(
            user=self.user, driver=self.driver, status='approved',
            requested_first_name='Анна', requested_last_name='Иванова')
        self.client.force_login(self.user)

    def test_overview_uses_shell_and_keeps_existing_links(self):
        resp = self.client.get(reverse('accounts:profile'))
        self.assertEqual(resp.status_code, 200)
        self.assertTemplateUsed(resp, 'accounts/cabinet_base.html')
        self.assertTemplateUsed(resp, 'accounts/profile.html')
        html = resp.content.decode()
        self.assertIn('class="pc-shell"', html)
        for name in ('profile_edit', 'my_applications', 'team', 'documents',
                     'app_sessions', 'my_responses', 'favorite_ads'):
            self.assertIn(reverse(f'accounts:{name}'), html)
        self.assertIn('Анна Иванова', html)
        self.assertIn('Регистрация на этап', html)
        self.assertIn('Мои отклики', html)
        self.assertIn('Избранное', html)

    def test_sections_render_in_shared_shell(self):
        pages = [
            ('profile_edit', 'Профиль пилота'),
            ('my_applications', 'Мои заявки на этапы'),
            ('team', 'Приглашения в команду'),
            ('documents', 'Мои документы'),
        ]
        for name, marker in pages:
            resp = self.client.get(reverse(f'accounts:{name}'))
            self.assertEqual(resp.status_code, 200, name)
            html = resp.content.decode()
            self.assertIn('class="pc-shell"', html, name)
            self.assertIn(marker, html, name)
            self.assertIn('aria-current="page"', html, name)

    def test_profile_edit_keeps_all_form_fields(self):
        resp = self.client.get(reverse('accounts:profile_edit'))
        html = resp.content.decode()
        for marker in ('name="photo_file"', 'name="middle_name"', 'name="birth_date"',
                       'name="birth_date_public"', 'name="city"', 'name="biography"',
                       'Сохранить изменения'):
            self.assertIn(marker, html)

    def test_profile_edit_post_saves_city_and_bio(self):
        resp = self.client.post(reverse('accounts:profile_edit'), {
            'middle_name': '',
            'birth_date': '',
            'city': 'Казань',
            'biography': 'Новая биография',
            'social_links-TOTAL_FORMS': '0',
            'social_links-INITIAL_FORMS': '0',
            'social_links-MIN_NUM_FORMS': '0',
            'social_links-MAX_NUM_FORMS': '1000',
        })
        self.assertRedirects(resp, reverse('accounts:profile'), fetch_redirect_response=False)
        self.driver.refresh_from_db()
        self.assertEqual(self.driver.city, 'Казань')
        self.assertEqual(self.driver.biography, 'Новая биография')

    def test_pending_profile_uses_shell(self):
        pending_user = User.objects.create_user(
            username='pendingcab', email='pendingcab@example.com', password='pw')
        DriverClaim.objects.create(
            user=pending_user, status='pending',
            requested_first_name='Иван', requested_last_name='Петров')
        self.client.force_login(pending_user)
        resp = self.client.get(reverse('accounts:profile'))
        self.assertEqual(resp.status_code, 200)
        self.assertTemplateUsed(resp, 'accounts/profile_pending.html')
        html = resp.content.decode()
        self.assertIn('class="pc-shell"', html)
        self.assertIn('Заявка на рассмотрении', html)
        self.assertIn('Иван Петров', html)

    def test_sessions_and_ads_pages_use_shell(self):
        pages = [
            ('accounts:app_sessions', 'Мои сессии из приложения'),
            ('accounts:app_sessions_analytics', 'Аналитика сессий'),
            ('accounts:app_sessions_compare', 'Сравнение сессий'),
            ('accounts:my_responses', 'Мои отклики'),
            ('accounts:favorite_ads', 'Избранные объявления'),
        ]
        for name, marker in pages:
            resp = self.client.get(reverse(name))
            self.assertEqual(resp.status_code, 200, name)
            html = resp.content.decode()
            self.assertIn('class="pc-shell"', html, name)
            self.assertIn(marker, html, name)
