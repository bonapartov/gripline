import hmac
import json
import logging
import secrets
from datetime import timedelta

from django.contrib import messages
from django.contrib.admin.views.decorators import staff_member_required
from django.contrib.auth import authenticate
from django.contrib.auth import login
from django.contrib.auth import logout
from django.contrib.auth import views as auth_views
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.contrib.auth.tokens import default_token_generator
from django.db import transaction
from django.http import FileResponse
from django.http import HttpResponse
from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.shortcuts import redirect
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone
from django.utils.encoding import force_bytes
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils.http import urlsafe_base64_encode
from django.views.decorators.csrf import csrf_exempt
from wagtail.images.models import Image
from wagtailcache.cache import nocache_page

from website.mail import send_templated_mail
from website.models import Driver
from website.services.balance_limits import ratelimit_post

from .forms import AddPilotRoleForm
from .forms import DriverProfileForm
from .forms import RegistrationForm
from .forms import SocialLinkFormSet
from .models import DriverClaim
from .models import PilotDocument
from .models import ReaderEmailCode
from .models import SocialAuthSettings
from .models import UserProfile
from .verification import NEUTRAL_RESEND_MESSAGE
from .verification import confirm_email
from .verification import handle_existing_email
from .verification import is_email_verified
from .verification import mark_unverified
from .verification import resend_verification_emails
from .verification import user_from_token


logger = logging.getLogger(__name__)


def send_verification_email(user, request):
    token = default_token_generator.make_token(user)
    uid = urlsafe_base64_encode(force_bytes(user.pk))
    verification_url = request.build_absolute_uri(f'/accounts/verify-email/{uid}/{token}/')
    send_templated_mail('verification_email', 'Подтверждение регистрации на Gripline', [user.email], {
        'user': user,
        'verification_url': verification_url,
        'expiry_minutes': 30,
    })


@ratelimit_post('register_pilot', limit=20, window_seconds=3600)
def register(request):
    """Регистрация пилота по email: аккаунт создаётся сразу, но войти и подать заявку
    можно только после перехода по ссылке из письма (см. verify_email)."""
    if request.method == 'POST':
        form = RegistrationForm(request.POST)

        if form.is_valid():
            if handle_existing_email(form.cleaned_data['email'], request):
                return redirect('accounts:verification_sent')   # тот же ответ, что и для нового адреса
            user = form.save(commit=False)
            user.is_active = True
            user.save()
            profile = mark_unverified(user, city=form.cleaned_data.get('city', ''))
            driver_id = request.POST.get('driver_id') or ''
            if driver_id:
                try:
                    driver = Driver.objects.filter(pk=int(driver_id)).first()
                except (TypeError, ValueError):
                    driver = None
                if driver is not None:
                    profile.pending_driver = driver
                    profile.save(update_fields=['pending_driver', 'updated_at'])

            try:
                send_verification_email(user, request)
            except Exception:
                logger.exception('pilot register: письмо подтверждения не отправлено')
                user.delete()
                messages.error(request, 'Не удалось отправить письмо. Попробуйте позже.')
                return render(request, 'accounts/register.html', {'form': form})
            return redirect('accounts:verification_sent')
        else:
            messages.error(request, 'Пожалуйста, исправьте ошибки в форме.')
    else:
        form = RegistrationForm()

    return render(request, 'accounts/register.html', {'form': form})


def verification_sent(request):
    """Страница «Письмо отправлено»"""
    return render(request, 'accounts/verification_sent.html')


READER_CODE_TTL_MINUTES = 15
READER_CODE_MAX_ATTEMPTS = 5


def _safe_next_url(request, next_url):
    """Разрешаем редирект только на свой же сайт (после регистрации/входа)."""
    if next_url and url_has_allowed_host_and_scheme(
        next_url,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return next_url
    return ''


def _trial_text(value, hours, articles):
    """Подставляет {hours}/{articles} без .format — админский текст может
    содержать фигурные скобки."""
    return (value or '').replace('{hours}', str(hours)).replace('{articles}', str(articles))


def _reader_auth_context(request, **overrides):
    """Контекст страницы входа/регистрации читателя: вкладки, условия
    пробного доступа, согласия. Тексты — «Подписка → Тексты предложения»."""
    from website.models import PaywallOfferSettings
    from website.models import SubscriptionSettings

    cfg = SubscriptionSettings.get()
    offer = PaywallOfferSettings.get()
    trial_bullets = []
    if cfg.free_trial_enabled:
        for line in (offer.trial_bullets or '').splitlines():
            line = line.strip()
            if line:
                trial_bullets.append(
                    _trial_text(line, cfg.free_trial_hours, cfg.free_trial_articles)
                )
    raw_next = overrides.pop(
        'next', request.GET.get('next') or request.POST.get('next') or ''
    )
    context = {
        'next': _safe_next_url(request, raw_next) if raw_next else '',
        'active_tab': overrides.pop('active_tab', 'register'),
        'login_email': overrides.pop('login_email', ''),
        'email': overrides.pop('email', ''),
        'terms_checked': overrides.pop('terms_checked', False),
        # По умолчанию галочка рассылки отмечена; при ошибке формы сохраняем
        # выбор пользователя (снятую галочку обратно не ставим).
        'newsletter_checked': overrides.pop('newsletter_checked', True),
        'trial_activation': overrides.pop('trial_activation', 'now'),
        'trial_enabled': cfg.free_trial_enabled,
        'trial_bullets': trial_bullets,
        'trial_activate_text': _trial_text(
            offer.trial_activate_text, cfg.free_trial_hours, cfg.free_trial_articles
        ),
    }
    context.update(overrides)
    return context


@ratelimit_post('reader_register', limit=20, window_seconds=3600)
def reader_register(request):
    """Регистрация читателя (шаг 1): email → код подтверждения на почту.
    Включается переключателем «Регистрация читателей включена» в настройках подписки."""
    from urllib.parse import urlencode

    from website.models import SubscriptionSettings

    next_url = _safe_next_url(
        request, request.GET.get('next') or request.POST.get('next') or ''
    )

    if request.method == 'GET' and request.GET.get('tab') == 'login':
        query = {'source': 'reader'}
        if next_url:
            query['next'] = next_url
        return redirect(reverse('accounts:login') + '?' + urlencode(query))

    if not SubscriptionSettings.get().reader_registration_enabled:
        messages.info(request, 'Регистрация читателей пока недоступна.')
        query = {'next': next_url} if next_url else {}
        target = reverse('accounts:login')
        if query:
            target += '?' + urlencode(query)
        return redirect(target)

    if request.method == 'GET':
        return render(
            request,
            'accounts/reader_register.html',
            _reader_auth_context(request, next=next_url),
        )

    email = (request.POST.get('email') or '').strip().lower()
    terms_checked = bool(request.POST.get('terms'))
    newsletter_checked = bool(request.POST.get('newsletter'))
    trial_activation = 'later' if request.POST.get('trial_activation') == 'later' else 'now'

    def _render_form(**extra):
        return render(
            request,
            'accounts/reader_register.html',
            _reader_auth_context(
                request,
                email=email,
                next=next_url,
                terms_checked=terms_checked,
                newsletter_checked=newsletter_checked,
                trial_activation=trial_activation,
                **extra,
            ),
        )

    if not email or '@' not in email or '.' not in email.split('@')[-1]:
        messages.error(request, 'Укажите корректный email.')
        return _render_form()
    if not terms_checked:
        messages.error(
            request,
            'Нужно принять условия соглашения и дать согласие на обработку персональных данных.',
        )
        return _render_form()
    if User.objects.filter(email__iexact=email, is_active=True).exists():
        messages.error(request, 'На этот email уже есть аккаунт — войдите в единое окно входа.')
        return _render_form()

    now = timezone.now()
    code = f'{secrets.randbelow(1000000):06d}'
    # Старые неиспользованные коды для этого email больше не действуют.
    ReaderEmailCode.objects.filter(
        email__iexact=email, used_at__isnull=True
    ).update(used_at=now)
    ReaderEmailCode.objects.create(
        email=email,
        code=code,
        expires_at=now + timedelta(minutes=READER_CODE_TTL_MINUTES),
    )
    try:
        send_templated_mail(
            'reader_code',
            'Код подтверждения регистрации — Gripline',
            [email],
            {'code': code, 'expires_minutes': READER_CODE_TTL_MINUTES},
        )
    except Exception:
        logger.exception('reader register: письмо с кодом не отправлено')
        messages.error(request, 'Не удалось отправить письмо. Попробуйте позже.')
        return _render_form()

    request.session['reader_reg_email'] = email
    request.session['reader_reg_next'] = next_url
    request.session['reader_reg_newsletter'] = newsletter_checked
    request.session['reader_reg_trial_now'] = trial_activation == 'now'
    return redirect('accounts:reader_register_confirm')


@ratelimit_post('reader_register_confirm', limit=30, window_seconds=3600)
def reader_register_confirm(request):
    """Регистрация читателя (шаг 2): код из письма + пароль → аккаунт и вход."""
    from website.models import SubscriptionSettings

    if not SubscriptionSettings.get().reader_registration_enabled:
        for key in ('reader_reg_email', 'reader_reg_next', 'reader_reg_newsletter',
                    'reader_reg_trial_now'):
            request.session.pop(key, None)
        messages.info(request, 'Регистрация читателей пока недоступна.')
        return redirect('accounts:login')

    email = request.session.get('reader_reg_email')
    if not email:
        return redirect('accounts:reader_register')

    if request.method == 'POST':
        code = (request.POST.get('code') or '').strip()
        password1 = request.POST.get('password1') or ''
        password2 = request.POST.get('password2') or ''
        now = timezone.now()

        record = (
            ReaderEmailCode.objects
            .filter(email__iexact=email, used_at__isnull=True)
            .order_by('-created_at')
            .first()
        )
        if record is None or record.expires_at <= now or record.attempts >= READER_CODE_MAX_ATTEMPTS:
            messages.error(request, 'Код истёк или недействителен — запросите новый.')
            return redirect('accounts:reader_register')

        if not hmac.compare_digest(record.code, code):
            record.attempts += 1
            record.save(update_fields=['attempts'])
            messages.error(request, 'Неверный код. Проверьте письмо и попробуйте ещё раз.')
            return render(request, 'accounts/reader_register_confirm.html', {'email': email})

        if len(password1) < 8:
            messages.error(request, 'Пароль должен быть не короче 8 символов.')
            return render(request, 'accounts/reader_register_confirm.html', {'email': email})
        if password1 != password2:
            messages.error(request, 'Пароли не совпадают.')
            return render(request, 'accounts/reader_register_confirm.html', {'email': email})

        newsletter = bool(request.session.get('reader_reg_newsletter'))
        try:
            with transaction.atomic():
                locked = ReaderEmailCode.objects.select_for_update().get(pk=record.pk)
                if locked.used_at is not None or locked.expires_at <= now:
                    raise ValueError('code already used')
                if User.objects.filter(email__iexact=email).exists():
                    raise ValueError('email exists')
                user = User(username=email, email=email)
                user.set_password(password1)
                user.save()
                # Берём именно user.profile (создан сигналом): тот же
                # закэшированный на user объект, иначе последующий
                # post_save User (login обновляет last_login) перезапишет
                # roles=[] устаревшим экземпляром.
                profile, _ = UserProfile.objects.get_or_create(user=user)
                profile.email_verified = True
                profile.roles = ['reader']
                profile.newsletter_opt_in = newsletter
                profile.save(update_fields=[
                    'email_verified', 'roles', 'newsletter_opt_in', 'updated_at',
                ])
                user.profile = profile
                locked.used_at = timezone.now()
                locked.save(update_fields=['used_at'])
        except Exception:
            logger.exception('reader register confirm failed')
            messages.error(request, 'Не удалось завершить регистрацию. Начните заново.')
            return redirect('accounts:reader_register')

        login(request, user, backend='django.contrib.auth.backends.ModelBackend')
        next_url = _safe_next_url(request, request.session.pop('reader_reg_next', ''))
        trial_now = request.session.pop('reader_reg_trial_now', True)
        request.session.pop('reader_reg_newsletter', None)
        request.session.pop('reader_reg_email', None)
        messages.success(request, 'Регистрация завершена. Добро пожаловать!')
        # «Сейчас» — сразу возвращаем к статье, где стартует пробный доступ;
        # «Позже» — в личный кабинет, пробный доступ начнётся при первом чтении.
        if trial_now and next_url:
            return redirect(next_url)
        return redirect(reverse('subscription_account'))

    return render(request, 'accounts/reader_register_confirm.html', {'email': email})


def _pilot_candidates(user):
    return Driver.objects.filter(first_name__iexact=user.first_name, last_name__iexact=user.last_name)


def verify_email(request, uidb64, token):
    """Ссылка из письма: подтверждает email и продолжает регистрацию пилота — заявка (и уведомление
    админу) появляется только теперь. Данные берутся из БД, а не из сессии: ссылку можно открыть
    в другом браузере. Заблокированный аккаунт ссылкой не оживляется."""
    user = user_from_token(uidb64, token)
    if user is None:
        return render(request, 'accounts/verification_failed.html')

    first_time = confirm_email(user)
    profile = user.profile

    if DriverClaim.objects.filter(user=user).exists():
        messages.success(request, 'Email подтверждён! Теперь вы можете войти.')
        return redirect('accounts:login')

    if profile.pending_driver_id:
        selected_driver = profile.pending_driver
        if selected_driver is not None:
            DriverClaim.objects.create(
                user=user, driver=selected_driver,
                requested_first_name=selected_driver.first_name,
                requested_last_name=selected_driver.last_name,
                requested_city=profile.city, status='pending',
            )
            profile.pending_driver = None
            profile.save(update_fields=['pending_driver', 'updated_at'])
            messages.success(request, 'Email подтверждён! Заявка на привязку к пилоту отправлена администратору.')
            return redirect('accounts:login')

    if not (user.first_name and user.last_name):
        messages.success(request, 'Email подтверждён! Теперь вы можете войти.')
        return redirect('accounts:login')

    candidates = _pilot_candidates(user)
    if candidates.exists():
        if first_time:
            from website.claim_notify import (
                notify_admins_registration_without_claim,
            )
            transaction.on_commit(lambda: notify_admins_registration_without_claim(
                user, user.first_name, user.last_name, profile.city, candidates.count()))
        messages.success(request, 'Email подтверждён! Теперь выберите своего пилота.')
        target = reverse('accounts:select_driver')
        if request.user.is_authenticated and request.user.pk == user.pk:
            return redirect(target)
        return redirect(f"{reverse('accounts:login')}?next={target}")

    DriverClaim.objects.create(
        user=user, requested_first_name=user.first_name, requested_last_name=user.last_name,
        requested_city=profile.city, status='pending',
    )
    messages.success(request, 'Email подтверждён! Заявка отправлена администратору.')
    return redirect('accounts:login')


@ratelimit_post('resend_verification', limit=10, window_seconds=3600)
def resend_verification(request):
    """Повторная отправка письма с подтверждением (ответ одинаковый для любого адреса)."""
    if request.method == 'POST':
        resend_verification_emails(request.POST.get('email'), request)
        messages.success(request, NEUTRAL_RESEND_MESSAGE)
        return redirect('accounts:verification_sent')
    return render(request, 'accounts/verification_resend.html')


@login_required
def select_driver(request):
    """Выбор своего пилота среди однофамильцев. Список считается по БД для request.user —
    ничего из сессии не доверяем, выбрать можно только пилота из этого списка."""
    user = request.user
    if not is_email_verified(user):
        messages.error(request, 'Сначала подтвердите email — письмо со ссылкой отправлено при регистрации.')
        return redirect('accounts:resend_verification')
    if DriverClaim.objects.filter(user=user).exists():
        return redirect('accounts:profile')

    found = _pilot_candidates(user)
    if not found.exists():
        return redirect('accounts:profile')
    city = user.profile.city

    if request.method == 'POST':
        selected_id = request.POST.get('driver_id')
        allowed = {str(d.id): d for d in found}

        if selected_id != 'none' and selected_id not in allowed:
            messages.error(request, 'Выберите пилота из списка.')
            return redirect('accounts:select_driver')

        driver = None if selected_id == 'none' else allowed[selected_id]
        DriverClaim.objects.create(
            user=user, driver=driver,
            requested_first_name=user.first_name, requested_last_name=user.last_name,
            requested_city=city, status='pending',
        )
        if driver:
            messages.success(request, f'Заявка на привязку к {driver.full_name} отправлена администратору.')
        else:
            messages.success(request, 'Ваша заявка отправлена администратору.')
        return redirect('accounts:profile')

    return render(request, 'accounts/select_driver.html', {
        'drivers': [{'id': d.id, 'name': d.full_name, 'city': d.city or ''} for d in found],
        'first_name': user.first_name,
        'last_name': user.last_name,
    })


def _resend_url_for(user):
    from .roles import organizer_profile
    if organizer_profile(user) is not None:
        return reverse('organizers:organizer_resend_verification')
    try:
        if user.profile.pending_team_name:
            return reverse('teams:team_resend_verification')
    except Exception:  # noqa: BLE001
        pass
    return reverse('accounts:resend_verification')


def _finish_login(request, user, next_url=None, backend=None):
    """Общая часть успешного входа: проверка почты и маршрут по ролям."""
    from .roles import get_non_organizer_roles
    from .roles import organizer_profile

    if not is_email_verified(user):
        messages.error(request, 'Подтвердите email: мы отправляли письмо со ссылкой. Можно запросить новое.')
        return redirect(_resend_url_for(user))
    if not user.is_active:
        messages.error(request, 'Аккаунт заблокирован. Обратитесь к администратору.')
        return redirect('accounts:login')

    if next_url is None:
        raw_next = request.POST.get('next') or request.GET.get('next') or ''
        next_url = _safe_next_url(request, raw_next)

    if backend:
        login(request, user, backend=backend)
    else:
        login(request, user)
    request.session.pop('post_login_next', None)
    org = organizer_profile(user)
    if org is not None:
        request.session.pop('active_role', None)
        if next_url:
            return redirect(next_url)
        if org.status == 'active':
            return redirect('organizers:dashboard')
        return redirect('organizers:pending')

    roles = get_non_organizer_roles(user)
    if len(roles) == 1:
        request.session['active_role'] = roles[0]['key']
        return redirect(next_url or roles[0]['url'])
    if len(roles) > 1:
        request.session.pop('active_role', None)
        if next_url:
            request.session['post_login_next'] = next_url
        return redirect('accounts:role_switch')
    request.session.pop('active_role', None)
    return redirect(next_url or reverse('accounts:profile'))


def login_view(request):
    """Единое окно входа по email и паролю для всех ролей."""
    source = request.POST.get('source') or request.GET.get('source') or ''
    raw_next = request.POST.get('next') or request.GET.get('next') or ''

    if request.method == 'POST':
        email = (request.POST.get('email') or '').strip()
        password = request.POST.get('password') or ''

        candidates = list(User.objects.filter(email__iexact=email)) if email else []
        usernames = list(dict.fromkeys(user_obj.username for user_obj in candidates))
        if not usernames and email:
            usernames = [email]

        matched = []
        for username in usernames:
            user = authenticate(request, username=username, password=password)
            if user is not None and all(user.pk != other.pk for other in matched):
                matched.append(user)

        if len(matched) == 1:
            return _finish_login(request, matched[0])

        if len(matched) > 1:
            # Старые дубли email: пароль подошёл к нескольким аккаунтам.
            request.session['login_choice_ids'] = [user.pk for user in matched]
            request.session['login_choice_next'] = _safe_next_url(request, raw_next)
            return redirect('accounts:choose_account')

        messages.error(request, 'Неверный email или пароль')

    return render(request, 'accounts/login.html', {
        'email': (request.POST.get('email') or request.GET.get('email') or '').strip(),
        'source': source,
        'next': raw_next,
    })


@nocache_page
def choose_account(request):
    """Выбор аккаунта, если старый дубль email совпал по паролю с несколькими."""
    from .roles import candidate_label

    ids = request.session.get('login_choice_ids') or []
    if not ids:
        return redirect('accounts:login')
    accounts = list(User.objects.filter(pk__in=ids).select_related('profile'))
    if len(accounts) <= 1:
        request.session.pop('login_choice_ids', None)
        if accounts:
            return _finish_login(
                request, accounts[0], request.session.pop('login_choice_next', ''),
                backend='django.contrib.auth.backends.ModelBackend',
            )
        return redirect('accounts:login')

    next_url = request.session.get('login_choice_next') or ''
    if request.method == 'POST':
        try:
            pk = int(request.POST.get('user_id', ''))
        except (TypeError, ValueError):
            pk = None
        user = next((item for item in accounts if item.pk == pk), None)
        if user is None:
            messages.error(request, 'Выберите аккаунт из списка.')
        else:
            request.session.pop('login_choice_ids', None)
            request.session.pop('login_choice_next', None)
            return _finish_login(
                request, user, next_url,
                backend='django.contrib.auth.backends.ModelBackend',
            )

    return render(request, 'accounts/choose_account.html', {
        'accounts': [{'user': user, 'label': candidate_label(user)} for user in accounts],
        'next': next_url,
    })


@login_required
@nocache_page
def role_switch(request):
    """Выбор кабинета для аккаунта с несколькими ролями."""
    from .roles import organizer_profile
    from .roles import role_by_key
    from .roles import get_non_organizer_roles

    user = request.user
    org = organizer_profile(user)
    if org is not None:
        return redirect('organizers:dashboard' if org.status == 'active' else 'organizers:pending')

    roles = get_non_organizer_roles(user)
    next_url = _safe_next_url(
        request,
        request.POST.get('next') or request.GET.get('next')
        or request.session.get('post_login_next') or '',
    )

    if request.method == 'POST':
        role = role_by_key(user, request.POST.get('role', ''))
        if role is None:
            messages.error(request, 'Эта роль недоступна.')
            return redirect('accounts:role_switch')
        request.session['active_role'] = role['key']
        request.session.pop('post_login_next', None)
        return redirect(next_url or role['url'])

    if len(roles) == 1:
        request.session['active_role'] = roles[0]['key']
        request.session.pop('post_login_next', None)
        return redirect(next_url or roles[0]['url'])
    if not roles:
        return redirect('accounts:profile')

    return render(request, 'accounts/role_switch.html', {
        'roles': roles,
        'next': next_url,
    })


@login_required
@nocache_page
def add_pilot_role(request):
    """Добавление роли пилота к существующему аккаунту (читатель/менеджер)."""
    from .roles import ROLE_PILOT
    from .roles import default_role_home
    from .roles import organizer_profile
    from .roles import role_by_key

    user = request.user
    if organizer_profile(user) is not None:
        return redirect(default_role_home(user))
    home = default_role_home(user)
    next_url = _safe_next_url(request, request.POST.get('next') or request.GET.get('next') or '')

    if role_by_key(user, ROLE_PILOT):
        messages.info(request, 'Роль пилота уже активна.')
        return redirect(next_url or home)
    if DriverClaim.objects.filter(user=user, status='pending').exists():
        messages.info(request, 'Заявка на роль пилота уже на рассмотрении администратора.')
        return redirect(next_url or home)

    candidates = None
    names = None
    form = AddPilotRoleForm(request.POST or None, initial={
        'first_name': user.first_name,
        'last_name': user.last_name,
        'city': getattr(getattr(user, 'profile', None), 'city', ''),
    })

    if request.method == 'POST':
        driver_id = request.POST.get('driver_id')
        if driver_id:
            first_name = (request.POST.get('first_name') or '').strip()
            last_name = (request.POST.get('last_name') or '').strip()
            city = (request.POST.get('city') or '').strip()
            allowed = {
                str(d.pk): d for d in Driver.objects.filter(
                    first_name__iexact=first_name, last_name__iexact=last_name,
                )
            }
            if driver_id != 'none' and driver_id not in allowed:
                messages.error(request, 'Выберите пилота из списка.')
                return redirect('accounts:add_pilot_role')
            driver = None if driver_id == 'none' else allowed[driver_id]
            DriverClaim.objects.create(
                user=user, driver=driver,
                requested_first_name=first_name, requested_last_name=last_name,
                requested_city=city, status='pending',
            )
            messages.success(request, 'Заявка на роль пилота отправлена администратору.')
            return redirect(next_url or home)

        if form.is_valid():
            first_name = form.cleaned_data['first_name'].strip()
            last_name = form.cleaned_data['last_name'].strip()
            city = form.cleaned_data.get('city', '').strip()
            matches = list(Driver.objects.filter(
                first_name__iexact=first_name, last_name__iexact=last_name,
            ).values('id', 'first_name', 'last_name', 'city'))
            if matches:
                candidates = [{
                    'id': d['id'],
                    'name': ' '.join(part for part in (d['first_name'], d['last_name']) if part),
                    'city': d['city'] or '',
                } for d in matches]
                names = {'first_name': first_name, 'last_name': last_name, 'city': city}
            else:
                DriverClaim.objects.create(
                    user=user, requested_first_name=first_name,
                    requested_last_name=last_name, requested_city=city,
                    status='pending',
                )
                messages.success(request, 'Заявка на роль пилота отправлена администратору.')
                return redirect(next_url or home)
        else:
            messages.error(request, 'Пожалуйста, исправьте ошибки в форме.')

    return render(request, 'accounts/add_pilot_role.html', {
        'form': form,
        'candidates': candidates,
        'names': names,
        'next': next_url,
        'back_url': next_url or home,
    })


def _documents_context(request):
    """Контекст блока «Мои документы» (accounts/_documents_card.html)."""
    from applications import document_kinds
    from applications import health_consent
    from applications import reminders

    from . import telegram_link
    profile = getattr(request.user, 'profile', None)
    return {
        'health_text': health_consent.PILOT_TEXT,
        'pilot_docs': profile.documents.all() if profile else [],
        'doc_alerts': reminders.alerts(profile),
        'doc_kinds': document_kinds.VAULT_CHOICES,
        'telegram_connected': bool(profile and profile.telegram_notifications and profile.telegram_id),
        'telegram_available': bool(telegram_link.bot_username()),
        'is_minor_profile': bool(profile and profile.is_minor),
        'parent_email': profile.parent_email if profile else '',
    }


@login_required
def profile(request, section='overview'):
    """Личный кабинет пилота: обзор и разделы по section."""
    # Вход в приложение SetupKart через Яндекс/VK приводит сюда — вернуть в приложение.
    from website.setupkart.auth import pending_redirect
    back = pending_redirect(request)
    if back is not None:
        return back
    try:
        claim = DriverClaim.objects.filter(
            user=request.user,
            status='approved'
        ).latest('created_at')

        if claim.driver:
            driver = claim.driver

            profile = getattr(request.user, 'profile', None)

            if request.method == 'POST':
                form = DriverProfileForm(request.POST, request.FILES, instance=driver, profile=profile)
                formset = SocialLinkFormSet(request.POST, instance=driver)

                if form.is_valid() and formset.is_valid():
                    driver = form.save(commit=False)

                    if 'photo_file' in request.FILES:
                        photo_file = request.FILES['photo_file']
                        wagtail_image = Image.objects.create(
                            title=f"{driver.full_name} - фото профиля",
                            file=photo_file
                        )
                        driver.photo = wagtail_image

                    driver.save()
                    formset.save()

                    # Сохраняем поля UserProfile
                    if profile:
                        if driver.city is not None:
                            profile.city = driver.city
                        # Отчество — только если ещё не было заполнено
                        new_middle = form.cleaned_data.get('middle_name', '').strip()
                        if new_middle and not profile.middle_name:
                            profile.middle_name = new_middle
                        # Дата рождения и галочка публикации
                        profile.birth_date = form.cleaned_data.get('birth_date')
                        profile.birth_date_public = form.cleaned_data.get('birth_date_public', False)
                        profile.save()

                    messages.success(request, 'Изменения сохранены')
                    return redirect('accounts:profile')
            else:
                form = DriverProfileForm(instance=driver, profile=profile)
                formset = SocialLinkFormSet(instance=driver)

            from applications.models import Application
            from organizers.models import Stage as OrgStage
            from teams.models import TeamInvitation
            pending_invitations = TeamInvitation.objects.filter(
                driver=driver, status='pending'
            ).select_related('team', 'race_class')
            from django.utils import timezone
            has_registrable_stages = OrgStage.objects.filter(
                is_published=True,
                championship__is_published=True,
                wagtail_page__isnull=False,
                end_date__gte=timezone.now(),
            ).exists()
            # Свои заявки и заявки, которые подала за пилота его команда (черновики команды — нет).
            from django.db.models import Q
            my_applications = Application.objects.filter(
                Q(submitted_by=request.user, team_entry__isnull=True)
                | Q(pilot__driver=driver, team_entry__isnull=False) & ~Q(status='draft')
            ).select_related('stage', 'stage__championship', 'race_class', 'team_entry__team'
                             ).order_by('-created_at')[:10]
            section_templates = {
                'edit': 'accounts/profile_edit.html',
                'applications': 'accounts/profile_applications.html',
                'team': 'accounts/profile_team.html',
                'documents': 'accounts/profile_documents.html',
            }
            active_sections = {
                'overview': 'overview',
                'edit': 'profile',
                'applications': 'applications',
                'team': 'team',
                'documents': 'documents',
            }
            template_name = section_templates.get(section, 'accounts/profile.html')
            if request.method == 'POST':
                template_name = 'accounts/profile_edit.html'
            return render(request, template_name, {
                'driver': driver,
                'claim': claim,
                'form': form,
                'formset': formset,
                'active_section': active_sections.get(section, 'overview'),
                **_documents_context(request),
                'pending_invitations': pending_invitations,
                'has_registrable_stages': has_registrable_stages,
                'my_applications': my_applications,
            })
        else:
            messages.warning(request, 'Ваша заявка ещё не подтверждена администратором.')
            return render(request, 'accounts/profile_pending.html', {
                'claim': claim,
                'active_section': 'overview',
                **_documents_context(request),
            })

    except DriverClaim.DoesNotExist:
        pending = DriverClaim.objects.filter(user=request.user, status='pending').first()
        if pending:
            return render(request, 'accounts/profile_pending.html', {
                'claim': pending,
                'active_section': 'overview',
                **_documents_context(request),
            })
        # OAuth users (social_django) → onboarding
        has_social = request.user.social_auth.exists() if hasattr(request.user, 'social_auth') else False
        if has_social:
            return _redirect_by_role(request.user, request)
        messages.warning(request, 'У вас нет активной заявки. Зарегистрируйтесь как пилот.')
        return redirect('accounts:register')


def logout_view(request):
    """Выход пользователя. Для демо-аккаунта сразу освобождаем DemoSlot."""
    if getattr(request.user, 'is_authenticated', False):
        from website.services.demo import release_demo_slot
        release_demo_slot(request.user)
    logout(request)
    return redirect('choose_role')


@staff_member_required
def process_claim_api(request):
    """API для подтверждения/отклонения заявок"""
    if request.method == 'POST':
        data = json.loads(request.body)
        claim_id = data.get('claim_id')
        action = data.get('action')

        try:
            claim = DriverClaim.objects.get(id=claim_id)

            if action == 'approve':
                driver_id = data.get('driver_id')
                from website.models import Driver
                driver = Driver.objects.get(id=driver_id)

                # Привязываем пилота к пользователю
                claim.user.profile.driver = driver
                claim.user.profile.save()

                claim.driver = driver
                claim.status = 'approved'
                claim.reviewed_by = request.user
                claim.reviewed_at = timezone.now()
                claim.save()

                return JsonResponse({'success': True})

            elif action == 'reject':
                claim.status = 'rejected'
                claim.admin_comment = data.get('comment', '')
                claim.reviewed_by = request.user
                claim.reviewed_at = timezone.now()
                claim.save()

                return JsonResponse({'success': True})

        except Exception as e:
            return JsonResponse({'success': False, 'error': str(e)})

    return JsonResponse({'success': False, 'error': 'Method not allowed'})


@login_required
def upload_pilot_document(request):
    """AJAX: загрузка документа в личное хранилище пилота"""
    if request.method != 'POST':
        return JsonResponse({'error': 'Method not allowed'}, status=405)

    profile = getattr(request.user, 'profile', None)
    if not profile:
        return JsonResponse({'error': 'Профиль не найден'}, status=404)

    from applications import document_kinds
    from applications import vault
    kind = request.POST.get('kind') or document_kinds.OTHER
    if kind not in dict(document_kinds.VAULT_CHOICES):
        return JsonResponse({'error': 'Неизвестный тип документа'}, status=400)
    fixed = document_kinds.is_fixed(kind)
    name = document_kinds.label(kind) if fixed else request.POST.get('name', '').strip()
    doc_number = request.POST.get('doc_number', '').strip()
    file = request.FILES.get('file')
    expiry_date = None
    if request.POST.get('expiry_date'):
        from datetime import datetime as dt
        try:
            expiry_date = dt.strptime(request.POST['expiry_date'], '%Y-%m-%d').date()
        except ValueError:
            expiry_date = None

    if not name or not file:
        return JsonResponse({'error': 'Название и файл обязательны'}, status=400)
    if fixed and expiry_date is None:
        return JsonResponse({'error': 'Укажите срок действия — по нему придёт напоминание'}, status=400)
    from applications import health_consent
    if health_consent.needed(kind) and not health_consent.given(request.POST):
        return JsonResponse({'error': health_consent.ERROR}, status=400)

    # Документ постоянного типа один: новый заменяет прежний (в старых заявках — свои копии).
    previous = list(profile.documents.filter(kind=kind)) if fixed else []
    replaced = [d.id for d in previous]
    doc = PilotDocument(
        profile=profile, kind=kind, name=name, doc_number=doc_number, file=file, expiry_date=expiry_date,
    )
    if health_consent.needed(kind):
        health_consent.stamp(doc, request.user)
    doc.save()
    vault.replace_previous(previous)
    return JsonResponse({
        'success': True,
        'replaced': replaced,
        'id': doc.id,
        'name': doc.name,
        'doc_number': doc.doc_number,
        'file_url': reverse('accounts:serve_pilot_document', args=[doc.id]),
        'ics_url': reverse('accounts:pilot_document_ics', args=[doc.id]) if doc.expiry_date else '',
        'expiry_date': expiry_date.strftime('%d.%m.%Y') if expiry_date else '',
        'is_expired': doc.is_expired,
        'expires_soon': doc.expires_soon,
    })


@login_required
def delete_pilot_document(request, doc_id):
    """AJAX: удаление документа из личного хранилища"""
    if request.method != 'POST':
        return JsonResponse({'error': 'Method not allowed'}, status=405)

    profile = getattr(request.user, 'profile', None)
    doc = get_object_or_404(PilotDocument, pk=doc_id, profile=profile)
    doc.file.delete(save=False)
    doc.delete()
    return JsonResponse({'success': True})


@login_required
def serve_pilot_document(request, doc_id):
    """
    Отдаёт файл личного документа пилота (паспорт, лицензия и т.д.) только
    владельцу. Раньше шаблон ссылался прямо на doc.file.url — это публичный
    /media/ путь, который nginx отдаёт БЕЗ какой-либо проверки прав (см.
    /etc/nginx/sites-available/gripline: location /media/ — голый alias).
    Оригинальное имя файла на первой загрузке nginx/Django не рандомизирует
    (суффикс добавляется только при коллизии имён), поэтому URL вида
    /media/pilot_documents/passport_ivanov.jpg был предсказуем и полностью
    публичен — любой, кто узнал или угадал имя файла, мог скачать чужой
    паспорт без авторизации. Прод-nginx закрыт на уровне location (deny),
    единственный путь к файлу теперь — через эту вьюху.

    as_attachment=True обязателен: без него FileResponse отдаёт
    Content-Disposition: inline, и браузер откроет файл в контексте origin
    gripline.ru согласно Content-Type, угаданному по расширению загруженного
    файла (mimetypes.guess_type по имени, а не по фактическому содержимому).
    Ничто не мешает пилоту назвать файл "паспорт.html" со скриптом внутри —
    это был бы хранимый XSS с сессией того, кто открыл "документ" (в
    applications-версии этой же вьюхи — сессией организатора, который
    проверяет заявку). С attachment браузер всегда скачивает файл, не
    выполняет его содержимое.
    """
    profile = getattr(request.user, 'profile', None)
    doc = get_object_or_404(PilotDocument, pk=doc_id, profile=profile)
    return FileResponse(
        doc.file.open('rb'), filename=doc.file.name.rsplit('/', 1)[-1], as_attachment=True,
    )


@nocache_page
@login_required
def pilot_document_ics(request, doc_id):
    """Файл календаря с напоминаниями о сроке документа из ЛК (только владельцу)."""
    from applications import reminders
    profile = getattr(request.user, 'profile', None)
    doc = get_object_or_404(PilotDocument, pk=doc_id, profile=profile, expiry_date__isnull=False)
    response = HttpResponse(reminders.ics(doc), content_type='text/calendar; charset=utf-8')
    response['Content-Disposition'] = f'attachment; filename="{reminders.ics_filename(doc)}"'
    return response


@login_required
def telegram_connect(request):
    """Кнопка «Подключить Telegram»: одноразовая ссылка на бота (accounts/telegram_link.py)."""
    from . import telegram_link
    profile = getattr(request.user, 'profile', None)
    if request.method != 'POST' or profile is None:
        return redirect('accounts:profile')
    url = telegram_link.start_link(profile)
    if not url:
        messages.error(request, 'Уведомления в Telegram сейчас недоступны. Попробуйте позже.')
        return redirect(reverse('accounts:profile') + '#documents')
    return redirect(url)


@login_required
def telegram_disconnect(request):
    from . import telegram_link
    profile = getattr(request.user, 'profile', None)
    if request.method == 'POST' and profile is not None:
        telegram_link.unlink(profile)
        messages.success(request, 'Уведомления в Telegram отключены.')
    return redirect(reverse('accounts:profile') + '#documents')


# ─── Яндекс OAuth ────────────────────────────────────────────────────────────

def _redirect_by_role(user, request=None):
    from teams.models import TeamClaim
    from teams.models import TeamManager

    org = getattr(user, 'organizer_profile', None)
    has_organizer_active = org is not None and org.status == 'active'
    has_organizer_pending = org is not None and org.status == 'pending'
    has_team = TeamManager.objects.filter(user=user, is_active=True).exists()
    has_driver_approved = DriverClaim.objects.filter(user=user, status='approved').exists()

    # Добавление второй роли: пользователь уже имеет роль, но хочет добавить новую
    if request is not None:
        yandex_role = request.session.get('yandex_role')
        has_pending_driver = DriverClaim.objects.filter(user=user, status='pending').exists()
        has_pending_team = TeamClaim.objects.filter(user=user, status='pending').exists()
        if yandex_role == 'pilot' and not has_driver_approved and not has_pending_driver:
            request.session['yandex_onboarding'] = True
            if not request.session.get('yandex_first_name'):
                request.session['yandex_first_name'] = user.first_name
                request.session['yandex_last_name'] = user.last_name
            return redirect('accounts:yandex_pilot_onboarding')
        if yandex_role == 'team' and not has_team and not has_pending_team:
            request.session['yandex_onboarding'] = True
            if not request.session.get('yandex_first_name'):
                request.session['yandex_first_name'] = user.first_name
                request.session['yandex_last_name'] = user.last_name
            return redirect('accounts:yandex_team_onboarding')

    # Мультироль: одобренный пилот + активный менеджер команды
    if has_driver_approved and has_team:
        if request is not None:
            active_role = request.session.get('active_role')
            if active_role == 'team':
                return redirect('teams:dashboard')
            if active_role == 'pilot':
                return redirect('accounts:profile')
        return redirect('accounts:yandex_role_switch')

    if has_organizer_active:
        return redirect('organizers:dashboard')
    if has_team:
        return redirect('teams:dashboard')
    if has_driver_approved:
        return redirect('accounts:profile')

    # Pending-заявки
    if has_organizer_pending:
        return redirect('organizers:pending')
    if DriverClaim.objects.filter(user=user, status='pending').exists():
        return redirect('accounts:profile')
    if TeamClaim.objects.filter(user=user, status='pending').exists():
        return redirect('teams:dashboard')

    # Нет ни одной роли — онбординг по роли из сессии
    if request is not None:
        role = request.session.get('yandex_role', 'pilot')
        # Разрешаем повторный онбординг (например после удаления заявки в админке)
        request.session['yandex_onboarding'] = True
        if not request.session.get('yandex_first_name'):
            request.session['yandex_first_name'] = user.first_name
            request.session['yandex_last_name'] = user.last_name
        url_map = {
            'pilot': 'accounts:yandex_pilot_onboarding',
            'team': 'accounts:yandex_team_onboarding',
            'organizer': 'accounts:yandex_organizer_onboarding',
        }
        return redirect(url_map.get(role, 'accounts:yandex_pilot_onboarding'))
    return redirect('accounts:profile')


def yandex_login(request):
    """Thin wrapper: store role in session then delegate to social-auth-app-django."""
    settings_obj = SocialAuthSettings.get()
    if not settings_obj.yandex_enabled:
        messages.error(request, 'Вход через Яндекс временно недоступен.')
        return redirect('accounts:login')
    role = request.GET.get('role', 'pilot')
    if role not in ('pilot', 'team', 'organizer'):
        role = 'pilot'
    # social-auth stores SOCIAL_AUTH_FIELDS_STORED_IN_SESSION fields from GET params
    from django.urls import reverse as _rev
    return redirect(_rev('social:begin', args=['yandex-oauth2']) + f'?role={role}')


@csrf_exempt
def vk_id_widget_complete(request):
    """
    Завершение входа для виджета VK ID SDK (OneTap).

    VK ID требует официальный SDK-виджет вместо прямого редиректа на
    id.vk.ru/authorize (иначе платформа блокирует вход: «Сервис заблокирован»).
    Виджет сам обменивает code на access_token в браузере (VKID.Auth.exchangeCode) —
    сервер code_verifier не видит и участвовать в обмене не может, поэтому
    здесь запускается только вторая половина стандартного pipeline
    python-social-auth: access_token → user_data() (проверка токена на стороне VK)
    → SOCIAL_AUTH_PIPELINE (создание/связывание пользователя) → login().
    """
    if request.method != 'POST':
        return JsonResponse({'error': 'Method not allowed'}, status=405)

    settings_obj = SocialAuthSettings.get()
    if not settings_obj.vk_enabled:
        return JsonResponse({'error': 'Вход через VK ID временно недоступен.'}, status=403)

    try:
        payload = json.loads(request.body)
    except (ValueError, TypeError):
        return JsonResponse({'error': 'Некорректный запрос.'}, status=400)

    access_token = payload.get('access_token')
    if not access_token:
        return JsonResponse({'error': 'Не получен access_token.'}, status=400)

    role = payload.get('role', 'pilot')
    if role not in ('pilot', 'team', 'organizer'):
        role = 'pilot'
    request.session['role'] = role
    for field in ('pilot_id', 'team_id', 'team_name'):
        value = payload.get(field)
        if value:
            request.session[field] = value

    from social_django.utils import load_backend
    from social_django.utils import load_strategy
    strategy = load_strategy(request)
    backend = load_backend(strategy, 'vk-id', redirect_uri=None)

    try:
        user = backend.do_auth(access_token, request=request)
    except Exception as e:
        return JsonResponse({'error': f'Ошибка VK ID: {e}'}, status=400)

    if not isinstance(user, User) or not user.is_active:
        return JsonResponse({'error': 'Не удалось войти через VK ID.'}, status=400)

    user.backend = f'{backend.__module__}.{backend.__class__.__name__}'
    login(request, user)
    return JsonResponse({'success': True, 'redirect': '/accounts/profile/'})


def vk_id_redirect_landing(request):
    """
    Landing-страница для redirectUrl VK ID SDK (https://gripline.ru/auth/complete/vk-id/).

    Для уже узнанной VK-сессии («Продолжить как …») виджет не отдаёт code
    через LOGIN_SUCCESS в исходной вкладке — вместо этого открывает окно
    с полноценным OAuth-редиректом сюда (?code=...&device_id=...). Здесь тот же
    VK ID SDK довершает обмен кода на access_token (code_verifier PKCE хранится
    в sessionStorage самим SDK и переживает переход в пределах одного окна),
    а дальше — тот же POST в vk_id_widget_complete, что и у обычного клика.

    Путь перехватывает social_django-роут auth/complete/vk-id/ раньше
    (см. mysite/urls.py) — сервер туда больше не заходит, code/device_id
    обрабатываются только в браузере.
    """
    settings_obj = SocialAuthSettings.get()
    return render(request, 'accounts/vk_id_redirect.html', {'social_auth': settings_obj})


def yandex_search_drivers(request):
    """AJAX: поиск Driver по имени/фамилии"""
    q = request.GET.get('q', '').strip()
    if len(q) < 2:
        return JsonResponse({'results': []})
    from django.db.models import Q as DQ

    from website.services.demo import without_demo
    drivers = without_demo(Driver.objects.filter(
        DQ(first_name__icontains=q) | DQ(last_name__icontains=q)
    )).values('id', 'first_name', 'last_name', 'city')[:20]
    results = [
        {
            'id': d['id'],
            'name': f"{d['first_name']} {d['last_name']}",
            'first_name': d['first_name'],
            'last_name': d['last_name'],
            'city': d['city'] or '',
        }
        for d in drivers
    ]
    return JsonResponse({'results': results})


def yandex_search_teams(request):
    """AJAX: поиск Team по названию"""
    from website.models import Team as WebTeam
    q = request.GET.get('q', '').strip()
    if len(q) < 2:
        return JsonResponse({'results': []})
    teams = WebTeam.objects.filter(name__icontains=q).values('id', 'name', 'city')[:20]
    return JsonResponse({'results': [{'id': t['id'], 'name': t['name'], 'city': t['city'] or ''} for t in teams]})


@login_required
def yandex_pilot_onboarding(request):
    has_claim = DriverClaim.objects.filter(user=request.user).exists()
    if not request.session.get('yandex_onboarding') and has_claim:
        return redirect('accounts:profile')

    first_name = request.session.get('yandex_first_name', request.user.first_name)
    last_name = request.session.get('yandex_last_name', request.user.last_name)

    # Auto-select pre-chosen pilot from choose-role modal
    preselected_id = request.session.pop('yandex_preselected_pilot_id', None)
    if preselected_id and request.method == 'GET':
        try:
            driver = Driver.objects.get(pk=preselected_id)
            if not DriverClaim.objects.filter(driver=driver, status='approved').exists():
                DriverClaim.objects.create(
                    user=request.user,
                    driver=driver,
                    requested_first_name=driver.first_name,
                    requested_last_name=driver.last_name,
                    status='pending',
                )
                for key in ('yandex_onboarding', 'yandex_first_name', 'yandex_last_name'):
                    request.session.pop(key, None)
                request.session['active_role'] = 'pilot'
                messages.success(request, 'Заявка на привязку профиля отправлена. Ожидайте подтверждения.')
                return redirect('accounts:profile')
        except Driver.DoesNotExist:
            pass

    if request.method == 'POST':
        action = request.POST.get('action')

        if action == 'select':
            driver_id = request.POST.get('driver_id')
            try:
                driver = Driver.objects.get(pk=driver_id)
            except Driver.DoesNotExist:
                messages.error(request, 'Пилот не найден.')
                return render(request, 'accounts/yandex_pilot_onboarding.html', {
                    'first_name': first_name, 'last_name': last_name,
                })
            if DriverClaim.objects.filter(driver=driver, status='approved').exists():
                messages.error(request, 'Этот профиль уже привязан к другому аккаунту. Обратитесь к администратору.')
                return render(request, 'accounts/yandex_pilot_onboarding.html', {
                    'first_name': first_name, 'last_name': last_name,
                })
            DriverClaim.objects.create(
                user=request.user,
                driver=driver,
                requested_first_name=driver.first_name,
                requested_last_name=driver.last_name,
                status='pending',
            )
            for key in ('yandex_onboarding', 'yandex_first_name', 'yandex_last_name'):
                request.session.pop(key, None)
            request.session['active_role'] = 'pilot'
            messages.success(request, 'Заявка на привязку профиля отправлена. Ожидайте подтверждения.')
            return redirect('accounts:profile')

        elif action == 'new':
            fn = request.POST.get('first_name', first_name).strip()
            ln = request.POST.get('last_name', last_name).strip()
            if not fn or not ln:
                messages.error(request, 'Введите имя и фамилию.')
                return render(request, 'accounts/yandex_pilot_onboarding.html', {
                    'first_name': first_name, 'last_name': last_name, 'show_new_form': True,
                })
            # Профиль пилота создаст сигнал при подтверждении заявки админом (accounts/signals.py)
            DriverClaim.objects.create(
                user=request.user,
                requested_first_name=fn,
                requested_last_name=ln,
                status='pending',
            )
            for key in ('yandex_onboarding', 'yandex_first_name', 'yandex_last_name'):
                request.session.pop(key, None)
            request.session['active_role'] = 'pilot'
            messages.success(request, 'Заявка отправлена. Профиль пилота появится на сайте после подтверждения администратором.')
            return redirect('accounts:profile')

    return render(request, 'accounts/yandex_pilot_onboarding.html', {
        'first_name': first_name,
        'last_name': last_name,
    })


@login_required
def yandex_team_onboarding(request):
    from teams.models import TeamClaim as _TC
    from teams.models import TeamManager as _TM
    has_claim = _TC.objects.filter(user=request.user).exists()
    if not request.session.get('yandex_onboarding') and has_claim:
        return redirect('teams:dashboard')

    # Auto-create team from name entered in choose-role modal before OAuth
    preselected_team_name = request.session.pop('yandex_preselected_team_name', None)
    if preselected_team_name and request.method == 'GET':
        from teams.models import TeamClaim as TC
        from teams.models import TeamManager as TM
        from website.models import Team as WebTeam
        # Команду и менеджера создаст сигнал при подтверждении заявки админом (teams/signals.py)
        TC.objects.create(
            user=request.user,
            requested_team_name=preselected_team_name,
            status='pending',
        )
        for key in ('yandex_onboarding', 'yandex_first_name', 'yandex_last_name'):
            request.session.pop(key, None)
        request.session['active_role'] = 'team'
        messages.success(request, 'Заявка отправлена. Команда появится на сайте после проверки администратором.')
        return redirect('teams:dashboard')

    # Auto-select pre-chosen team from choose-role modal
    preselected_team_id = request.session.pop('yandex_preselected_team_id', None)
    if preselected_team_id and request.method == 'GET':
        from website.models import Team as WebTeam
        try:
            team = WebTeam.objects.get(pk=preselected_team_id)
            if not _TM.objects.filter(team=team, is_active=True).exists():
                _TC.objects.create(
                    user=request.user,
                    team=team,
                    requested_team_name=team.name,
                    status='pending',
                )
                for key in ('yandex_onboarding', 'yandex_first_name', 'yandex_last_name'):
                    request.session.pop(key, None)
                request.session['active_role'] = 'team'
                messages.success(request, 'Заявка отправлена. Ожидайте подтверждения.')
                return redirect('teams:dashboard')
        except WebTeam.DoesNotExist:
            pass

    if request.method == 'POST':
        from teams.models import TeamClaim as TC
        from teams.models import TeamManager as TM
        from website.models import Team as WebTeam
        action = request.POST.get('action')

        if action == 'select':
            team_id = request.POST.get('team_id')
            try:
                team = WebTeam.objects.get(pk=team_id)
            except WebTeam.DoesNotExist:
                messages.error(request, 'Команда не найдена.')
                return render(request, 'accounts/yandex_team_onboarding.html')
            if TM.objects.filter(team=team, is_active=True).exists():
                messages.error(request, 'У этой команды уже есть менеджер. Обратитесь к администратору.')
                return render(request, 'accounts/yandex_team_onboarding.html')
            TC.objects.create(
                user=request.user,
                team=team,
                requested_team_name=team.name,
                status='pending',
            )
            for key in ('yandex_onboarding', 'yandex_first_name', 'yandex_last_name'):
                request.session.pop(key, None)
            request.session['active_role'] = 'team'
            messages.success(request, 'Заявка отправлена, ожидайте подтверждения.')
            return redirect('teams:dashboard')

        elif action == 'new':
            team_name = request.POST.get('team_name', '').strip()
            city = request.POST.get('city', '').strip()
            if not team_name:
                messages.error(request, 'Введите название команды.')
                return render(request, 'accounts/yandex_team_onboarding.html', {'show_new_form': True})
            # Команду и менеджера создаст сигнал при подтверждении заявки админом (teams/signals.py)
            TC.objects.create(
                user=request.user,
                requested_team_name=team_name,
                requested_city=city,
                status='pending',
            )
            for key in ('yandex_onboarding', 'yandex_first_name', 'yandex_last_name'):
                request.session.pop(key, None)
            request.session['active_role'] = 'team'
            messages.success(request, 'Заявка отправлена. Команда появится на сайте после проверки администратором.')
            return redirect('teams:dashboard')

    return render(request, 'accounts/yandex_team_onboarding.html')


@login_required
def yandex_organizer_onboarding(request):
    from organizers.models import OrganizerProfile as _OP
    has_profile = _OP.objects.filter(user=request.user).exists()
    if not request.session.get('yandex_onboarding') and has_profile:
        return redirect('organizers:dashboard')
    if request.method == 'POST':
        from organizers.models import OrganizerProfile
        phone = request.POST.get('phone', '').strip()
        telegram = request.POST.get('telegram', '').strip()
        OrganizerProfile.objects.get_or_create(
            user=request.user,
            defaults={'phone': phone, 'telegram': telegram, 'status': 'pending'},
        )
        for key in ('yandex_onboarding', 'yandex_first_name', 'yandex_last_name'):
            request.session.pop(key, None)
        return redirect('organizers:pending')
    return render(request, 'accounts/yandex_organizer_onboarding.html')


@login_required
def yandex_role_switch(request):
    """Старый адрес выбора роли — ведёт в единый выбор кабинета."""
    return role_switch(request)


class VerifyingPasswordResetConfirmView(auth_views.PasswordResetConfirmView):
    """Сброс пароля по ссылке из письма доказывает владение email — отмечаем его
    подтверждённым. Нужно учёткам, созданным мастером заявки на этап (новичок оставил
    email, пароль задаёт через «Забыли пароль?»): иначе вход отклонил бы их как
    неподтверждённых."""

    def form_valid(self, form):
        response = super().form_valid(form)
        from .models import UserProfile
        UserProfile.objects.get_or_create(user=form.user)
        confirm_email(form.user)
        return response
