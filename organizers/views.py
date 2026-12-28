import logging
from datetime import datetime
from functools import wraps

from django.contrib import messages
from django.contrib.auth import authenticate
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.contrib.auth.tokens import default_token_generator
from django.shortcuts import get_object_or_404
from django.shortcuts import redirect
from django.shortcuts import render
from django.utils import timezone
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode
from django.utils.text import slugify
from django.views.decorators.http import require_POST
from wagtail.models import Page

from accounts.verification import NEUTRAL_RESEND_MESSAGE
from accounts.verification import confirm_email
from accounts.verification import handle_existing_email
from accounts.verification import is_email_verified
from accounts.verification import mark_unverified
from accounts.verification import resend_verification_emails
from accounts.verification import user_from_token
from website.mail import send_templated_mail
from website.models import EventPage
from website.models import RaceClass

from .forms import ChampionshipForm
from .forms import OrganizerRegistrationForm
from .forms import StageForm
from .models import Championship
from .models import OrganizerProfile
from .models import OrganizerSettings
from .models import Stage


def active_organizer_required(view):
    """Кабинет и все действия организатора — только для одобренного профиля:
    на модерации — на страницу ожидания, отклонённому и не-организатору — отказ."""
    @login_required
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        profile = getattr(request.user, 'organizer_profile', None)
        if profile is None:
            messages.error(request, 'У вас нет прав организатора.')
            return redirect('/')
        if profile.status == 'pending':
            return redirect('organizers:pending')
        if profile.status != 'active':
            messages.error(request, 'Ваша заявка организатора была отклонена.')
            return redirect('/')
        return view(request, *args, **kwargs)
    return wrapper


@login_required
def organizer_pending(request):
    """Страница ожидания активации аккаунта организатора"""
    org = getattr(request.user, 'organizer_profile', None)
    if org and org.status == 'active':
        return redirect('organizers:dashboard')
    return render(request, 'organizers/pending.html')


_MONTHS_GENITIVE = (
    "января", "февраля", "марта", "апреля", "мая", "июня",
    "июля", "августа", "сентября", "октября", "ноября", "декабря",
)
_MONTHS_SHORT = (
    "янв", "фев", "мар", "апр", "май", "июн",
    "июл", "авг", "сен", "окт", "ноя", "дек",
)


def _local_dt(dt):
    if dt is None:
        return None
    return timezone.localtime(dt) if timezone.is_aware(dt) else dt


def _format_date_range(start, end):
    """«21–23 января 2027» / «28 декабря 2026 – 3 января 2027»."""
    start = _local_dt(start)
    end = _local_dt(end)
    if not start:
        return ""
    if not end or end.date() == start.date():
        return f"{start.day} {_MONTHS_GENITIVE[start.month - 1]} {start.year}"
    if start.year == end.year and start.month == end.month:
        return f"{start.day}–{end.day} {_MONTHS_GENITIVE[start.month - 1]} {start.year}"
    if start.year == end.year:
        return (
            f"{start.day} {_MONTHS_GENITIVE[start.month - 1]} – "
            f"{end.day} {_MONTHS_GENITIVE[end.month - 1]} {start.year}"
        )
    return (
        f"{start.day} {_MONTHS_GENITIVE[start.month - 1]} {start.year} – "
        f"{end.day} {_MONTHS_GENITIVE[end.month - 1]} {end.year}"
    )


def _stage_date_parts(start, end):
    """Короткая подпись для блока даты этапа: («21–23», «янв»)."""
    start = _local_dt(start)
    end = _local_dt(end)
    if not start:
        return "—", ""
    if end and end.date() != start.date():
        if start.year == end.year and start.month == end.month:
            day = f"{start.day}–{end.day}"
        else:
            day = f"{start.day}.{start.month:02d}–{end.day}.{end.month:02d}"
    else:
        day = str(start.day)
    return day, _MONTHS_SHORT[start.month - 1]


def _plural_ru(n, one, few, many):
    n = abs(n) % 100
    if 11 <= n <= 19:
        return many
    n %= 10
    if n == 1:
        return one
    if 2 <= n <= 4:
        return few
    return many


def _collect_stages(championships, now):
    """Этапы чемпионатов с рассчитанными статусами, датами и счётчиками заявок."""
    from applications.models import Application

    stages = []
    for champ in championships:
        for stage in champ.stages.all().order_by('start_date'):
            app_qs = Application.objects.filter(stage=stage)
            start_local = _local_dt(stage.start_date)
            end_local = _local_dt(stage.end_date)
            day_label, month_label = _stage_date_parts(stage.start_date, stage.end_date)
            stages.append({
                'id': stage.id,
                'title': stage.title,
                'championship_title': champ.title,
                'championship_id': champ.id,
                'championship_tyre_mode': champ.tyre_mode,
                'start_date': stage.start_date,
                'end_date': stage.end_date,
                'entry_fee': stage.entry_fee,
                'track': stage.track.name if stage.track else 'не указана',
                'wagtail_page': stage.wagtail_page,
                'is_published': stage.is_published,
                'reg_count': app_qs.exclude(status__in=['cancelled', 'rejected', 'draft']).count(),
                'reg_pending': app_qs.filter(status='submitted').count(),
                'registration_enabled': stage.registration_enabled,
                'registration_open': stage.registration_closed_reason() is None,
                'registration_deadline': stage.registration_deadline,
                'max_participants': stage.max_participants,
                'stage_tyres': [str(t) for t in stage.stage_tyres.select_related('brand', 'type').all()],
                'date_range': _format_date_range(stage.start_date, stage.end_date),
                'date_day': day_label,
                'date_month': month_label,
                'is_past': bool(end_local and end_local < now),
                'is_current': bool(start_local and end_local and start_local <= now <= end_local),
            })
    stages.sort(key=lambda x: x['start_date'] or datetime.min)
    return stages


@active_organizer_required
def dashboard(request):
    profile = request.user.organizer_profile
    championships = list(
        Championship.objects.filter(organizer=profile).order_by('-created_at')
    )
    now = timezone.now()

    # Собираем все этапы для чемпионатов организатора
    stages = _collect_stages(championships, now)

    # Группируем этапы по чемпионату для шаблона
    stages_by_champ = {}
    for s in stages:
        stages_by_champ.setdefault(s['championship_id'], []).append(s)

    champ_stats = {}
    for champ in championships:
        champ_stages = stages_by_champ.get(champ.id, [])
        champ_stats[champ.id] = {
            'stages_count': len(champ_stages),
            'reg_total': sum(s['reg_count'] for s in champ_stages),
            'reg_pending': sum(s['reg_pending'] for s in champ_stages),
        }

    new_applications_total = sum(s['reg_pending'] for s in stages)
    total_applications = sum(s['reg_count'] for s in stages)
    stages_with_pending = sum(1 for s in stages if s['reg_pending'])

    upcoming_stages = [s for s in stages if s['end_date'] and s['end_date'] >= now]
    nearest_stage = upcoming_stages[0] if upcoming_stages else None

    attention = []
    for s in sorted(
        (s for s in stages if s['reg_pending']),
        key=lambda x: (-x['reg_pending'], x['start_date'] or now),
    ):
        count = s['reg_pending']
        attention.append({
            'kind': 'applications',
            'count': count,
            'title': (
                f"{count} {_plural_ru(count, 'новая заявка', 'новые заявки', 'новых заявок')} — "
                f"{s['title']} «{s['championship_title']}»"
            ),
            'meta': (
                f"{s['date_range']} · {s['track']} · "
                f"{'регистрация открыта' if s['registration_open'] else 'регистрация закрыта'}"
            ),
            'stage_id': s['id'],
        })
    for champ in championships:
        if not champ.is_published:
            attention.append({
                'kind': 'draft',
                'count': None,
                'title': f"Черновик — «{champ.title}»",
                'meta': "Чемпионат не опубликован на сайте, этапы скрыты от участников",
                'champ_id': champ.id,
            })

    open_champ_ids = {s['championship_id'] for s in stages if s['reg_pending']}
    if nearest_stage:
        open_champ_ids.add(nearest_stage['championship_id'])
    if not open_champ_ids and championships:
        open_champ_ids.add(championships[0].id)

    published_championships_count = sum(1 for c in championships if c.is_published)
    draft_championships_count = len(championships) - published_championships_count

    # Получаем глобальные настройки
    settings_obj = OrganizerSettings.objects.first()
    default_commission = settings_obj.commission_default if settings_obj else 10
    default_payer = getattr(settings_obj, 'commission_payer', 'participant')
    
    # Комиссия организатора
    organizer_commission = profile.commission_percent
    organizer_payer = profile.commission_payer
    
    # Для отображения в блоке условий (берём первый чемпионат)
    first_champ = championships[0] if championships else None
    championship_commission = first_champ.commission_percent if first_champ and first_champ.commission_percent else None
    championship_payer = first_champ.commission_payer if first_champ and first_champ.commission_payer else None
    
    support_phone = settings_obj.support_phone if settings_obj else ""
    support_email = settings_obj.support_email if settings_obj else ""
    terms_text = settings_obj.terms_text if settings_obj else ""
    payments_enabled = settings_obj.payments_enabled if settings_obj else False

    return render(request, 'organizers/dashboard.html', {
        'championships': championships,
        'stages': stages,
        'stages_by_champ': stages_by_champ,
        'champ_stats': champ_stats,
        'new_applications_total': new_applications_total,
        'total_applications': total_applications,
        'stages_with_pending': stages_with_pending,
        'nearest_stage': nearest_stage,
        'attention': attention,
        'open_champ_ids': list(open_champ_ids),
        'published_championships_count': published_championships_count,
        'draft_championships_count': draft_championships_count,
        'default_commission': default_commission,
        'default_payer': default_payer,
        'organizer_commission': organizer_commission,
        'organizer_payer': organizer_payer,
        'championship_commission': championship_commission,
        'championship_payer': championship_payer,
        'support_phone': support_phone,
        'support_email': support_email,
        'terms_text': terms_text,
        'payments_enabled': payments_enabled,
    })

@active_organizer_required
def championship_detail(request, pk):
    """Страница мероприятия: этапы, быстрые действия и настройки."""
    championship = get_object_or_404(Championship, pk=pk, organizer__user=request.user)
    now = timezone.now()
    stages = _collect_stages([championship], now)
    stats = {
        'stages_count': len(stages),
        'reg_total': sum(s['reg_count'] for s in stages),
        'reg_pending': sum(s['reg_pending'] for s in stages),
        'published_count': sum(1 for s in stages if s['is_published']),
    }
    return render(request, 'organizers/championship_detail.html', {
        'championship': championship,
        'stages': stages,
        'stats': stats,
    })


@active_organizer_required
def championship_create(request):
    profile = request.user.organizer_profile

    if request.method == "POST":
        form = ChampionshipForm(request.POST, request.FILES)
        
        if form.is_valid():
            championship = form.save(commit=False)
            championship.organizer = profile
            
            # Slug
            from django.utils.text import slugify
            base_slug = slugify(championship.title)
            if not base_slug:
                base_slug = "championship"
            slug = base_slug
            counter = 1
            while Championship.objects.filter(slug=slug).exists():
                slug = f"{base_slug}-{counter}"
                counter += 1
            championship.slug = slug
            
            championship.save()

            # Сохраняем типы соревнований
            if form.cleaned_data.get('competition_types'):
                championship.competition_types.set(form.cleaned_data['competition_types'])

            # Сохраняем классы
            if form.cleaned_data.get('race_classes'):
                championship.race_classes.set(form.cleaned_data['race_classes'])

            # Сохраняем шины
            championship.default_tyres.set(form.cleaned_data.get('default_tyres') or [])

            # Обработка фото
            if 'cover_image' in request.FILES:
                from wagtail.images.models import Image as WagtailImage
                wagtail_image = WagtailImage.objects.create(
                    title=championship.title,
                    file=request.FILES['cover_image']
                )
                championship.cover_image = wagtail_image
                championship.save()
            
            # Создание Wagtail страницы
            from website.models import ChampionshipPage
            from website.models import SeasonArchivePage
            parent_page = (
                Page.objects.filter(slug="championships").first()
                or SeasonArchivePage.objects.live().first()
                or Page.objects.filter(depth=2).first()  # корневая страница сайта
            )
            if parent_page:
                wagtail_page = ChampionshipPage(
                    title=championship.title,
                    slug=championship.slug,
                    is_completed=False,
                )
                parent_page.add_child(instance=wagtail_page)
                wagtail_page.save_revision().publish()
                championship.wagtail_page = wagtail_page

                specific_page = wagtail_page.specific
                specific_page.championship_competition_types.clear()
                for ct in championship.competition_types.all():
                    specific_page.championship_competition_types.create(competition_type=ct)

                if championship.cover_image:
                    specific_page.cover_image = championship.cover_image
                    specific_page.save_revision().publish()

                championship.save()
            else:
                messages.warning(request, "Чемпионат создан, но страница в публичном каталоге не создана — нет подходящего родителя в дереве страниц.")

            messages.success(request, f"Чемпионат '{championship.title}' создан!")
            return redirect("organizers:dashboard")
        else:
            for field, errors in form.errors.items():
                for error in errors:
                    messages.error(request, f"{field}: {error}")
    else:
        form = ChampionshipForm()
    
    return render(request, "organizers/championship_form.html", {"form": form})

@active_organizer_required
def stage_create(request, championship_id):
    championship = get_object_or_404(Championship, id=championship_id, organizer__user=request.user)
    
    if request.method == 'POST':
        form = StageForm(request.POST)
        if form.is_valid():
            stage = form.save(commit=False)
            stage.championship = championship
            stage.save()  # Сигнал сам создаст StagePage и EventPage
            stage.stage_tyres.set(form.cleaned_data.get('stage_tyres') or [])

            messages.success(request, f'Этап "{stage.title}" создан!')
            return redirect('organizers:championship_detail', pk=championship.pk)
        else:
            for field, errors in form.errors.items():
                for error in errors:
                    messages.error(request, f"{field}: {error}")
    else:
        form = StageForm()
    
    return render(request, 'organizers/stage_form.html', {'form': form, 'championship': championship})
    
def organizer_register(request):
    if request.method == 'POST':
        form = OrganizerRegistrationForm(request.POST)
        if form.is_valid():
            if handle_existing_email(form.cleaned_data['email'], request):
                messages.success(request, 'Регистрация почти завершена! Проверьте почту.')   # как для нового адреса
                return redirect('organizers:organizer_verification_sent')
            user = form.save(commit=False)
            user.is_active = True
            user.save()
            mark_unverified(user)
            OrganizerProfile.objects.get_or_create(
                user=user,
                defaults={
                    'phone': form.cleaned_data.get('phone', ''),
                    'telegram': form.cleaned_data.get('telegram', ''),
                }
            )
            try:
                send_organizer_verification_email(user, request)
                messages.success(request, 'Регистрация почти завершена! Проверьте почту.')
                return redirect('organizers:organizer_verification_sent')
            except Exception:
                user.delete()
                logging.getLogger(__name__).exception('organizer register: письмо подтверждения не отправлено')
                messages.error(request, 'Не удалось отправить письмо. Попробуйте позже.')
        else:
            messages.error(request, 'Пожалуйста, исправьте ошибки в форме.')
    else:
        form = OrganizerRegistrationForm()
    return render(request, 'organizers/register.html', {'form': form})

def organizer_login(request):
    if request.method == 'POST':
        email = request.POST.get('email')
        password = request.POST.get('password')
        user = authenticate(request, username=email, password=password)
        if user is None:
            for candidate in User.objects.filter(email__iexact=email):
                user = authenticate(request, username=candidate.username, password=password)
                if user is not None:
                    break
        if user is not None:
            if not is_email_verified(user):
                messages.error(request, 'Подтвердите email: мы отправляли письмо со ссылкой. Можно запросить новое.')
                return redirect('organizers:organizer_resend_verification')
            if user.is_active:
                login(request, user)
                if hasattr(user, 'organizer_profile'):
                    return redirect('organizers:dashboard')
                from teams.models import TeamManager
                if TeamManager.objects.filter(user=user).exists():
                    return redirect('teams:dashboard')
                return redirect('accounts:profile')
            else:
                messages.error(request, 'Аккаунт не активирован. Проверьте почту.')
                return redirect('organizers:organizer_resend_verification')
        else:
            messages.error(request, 'Неверный email или пароль')
    return render(request, 'organizers/login.html')

def send_organizer_verification_email(user, request):
    token = default_token_generator.make_token(user)
    uid = urlsafe_base64_encode(force_bytes(user.pk))
    verification_url = request.build_absolute_uri(f'/organizers/verify-email/{uid}/{token}/')
    send_templated_mail('organizer_verification_email', 'Подтверждение регистрации организатора на Gripline', [user.email], {
        'user': user,
        'verification_url': verification_url,
        'expiry_minutes': 30,
    })


def organizer_verification_sent(request):
    return render(request, 'organizers/verification_sent.html')

def organizer_verify_email(request, uidb64, token):
    """Ссылка из письма: подтверждает email. Заблокированный аккаунт ссылкой не оживляется."""
    user = user_from_token(uidb64, token)
    if user is None:
        return render(request, 'organizers/verification_failed.html')
    confirm_email(user)
    OrganizerProfile.objects.get_or_create(user=user)
    messages.success(request, 'Email подтверждён! Теперь вы можете войти.')
    return redirect('organizers:login')


def organizer_resend_verification(request):
    """Повторная отправка письма (ответ одинаковый для любого адреса)."""
    if request.method == 'POST':
        resend_verification_emails(request.POST.get('email'), request)
        messages.success(request, NEUTRAL_RESEND_MESSAGE)
        return redirect('organizers:organizer_verification_sent')
    return render(request, 'organizers/verification_resend.html')


def _sync_event_pages_for_classes(championship, old_class_ids, new_class_ids):
    """Создаёт EventPages для новых классов и удаляет для убранных."""
    from website.models import EventOccurrence
    from website.models import RaceClassResultGroup

    added = new_class_ids - old_class_ids
    removed = old_class_ids - new_class_ids

    for stage in championship.stages.all():
        if not stage.wagtail_page:
            continue
        stage_page = stage.wagtail_page.specific

        # Удаляем EventPages для убранных классов
        if removed:
            groups_to_delete = RaceClassResultGroup.objects.filter(
                page__in=EventPage.objects.child_of(stage_page),
                race_class_id__in=removed,
            )
            for group in groups_to_delete:
                group.page.delete()

        # Создаём EventPages для новых классов
        existing_class_ids = set(
            RaceClassResultGroup.objects.filter(
                page__in=EventPage.objects.child_of(stage_page)
            ).values_list('race_class_id', flat=True)
        )
        for class_id in added - existing_class_ids:
            race_class = RaceClass.objects.get(id=class_id)
            base_slug = slugify(f"{stage.title}-{race_class.name}")
            slug = base_slug
            counter = 1
            while EventPage.objects.filter(slug=slug).exists():
                slug = f"{base_slug}-{counter}"
                counter += 1
            event_page = EventPage(
                title=stage.title,
                admin_title=f"{stage.title} - {race_class.name}",
                slug=slug,
                track=stage.track,
            )
            stage_page.add_child(instance=event_page)
            event_page.save_revision().publish()
            EventOccurrence.objects.create(
                event=event_page,
                start=stage.start_date,
                end=stage.end_date,
            )
            RaceClassResultGroup.objects.create(
                page=event_page,
                race_class=race_class,
            )


@active_organizer_required
def championship_edit(request, pk):
    championship = get_object_or_404(Championship, pk=pk, organizer__user=request.user)
    
    if request.method == 'POST':
        form = ChampionshipForm(request.POST, request.FILES, instance=championship)
        if form.is_valid():
            championship = form.save(commit=False)
            championship.save()
            
            # Обновляем типы соревнований (ManyToMany)
            if form.cleaned_data.get('competition_types'):
                championship.competition_types.set(form.cleaned_data['competition_types'])
            else:
                championship.competition_types.clear()

            # Обновляем классы
            old_class_ids = set(championship.race_classes.values_list('id', flat=True))
            if form.cleaned_data.get('race_classes'):
                championship.race_classes.set(form.cleaned_data['race_classes'])
            else:
                championship.race_classes.clear()
            new_class_ids = set(championship.race_classes.values_list('id', flat=True))

            # Синхронизируем EventPages: создаём новые, удаляем убранные классы
            _sync_event_pages_for_classes(championship, old_class_ids, new_class_ids)

            # Обновляем шины
            new_tyre_mode = form.cleaned_data.get('tyre_mode', Championship.TYRE_MODE_ALL)
            old_tyre_mode = Championship.objects.get(pk=championship.pk).tyre_mode if championship.pk else None

            if new_tyre_mode == Championship.TYRE_MODE_PER_STAGE:
                # Сбрасываем шины чемпионата
                championship.default_tyres.clear()
                # Если переключились с 'all' — предупреждаем
                if old_tyre_mode == Championship.TYRE_MODE_ALL:
                    from datetime import date
                    future_stages = championship.stages.filter(end_date__date__gte=date.today())
                    if future_stages.exists():
                        messages.warning(request, f'Выберите шины для этапов в «{championship.title}»')
            else:
                championship.default_tyres.set(form.cleaned_data.get('default_tyres') or [])

            # Обработка cover_image
            if 'cover_image' in request.FILES:
                from wagtail.images.models import Image as WagtailImage
                wagtail_image = WagtailImage.objects.create(
                    title=championship.title,
                    file=request.FILES['cover_image']
                )
                championship.cover_image = wagtail_image
                championship.save()
            
            # Обновляем Wagtail страницу, если есть
            if championship.wagtail_page:
                # ВАЖНО: используем .specific для доступа к полям ChampionshipPage
                wagtail_page = championship.wagtail_page.specific
                wagtail_page.title = championship.title
                wagtail_page.slug = championship.slug
                wagtail_page.save()
                
                # Синхронизация типов соревнований
                wagtail_page.championship_competition_types.clear()
                for ct in championship.competition_types.all():
                    wagtail_page.championship_competition_types.create(competition_type=ct)
            
            messages.success(request, 'Чемпионат обновлён!')
            return redirect('organizers:dashboard')
        else:
            for field, errors in form.errors.items():
                for error in errors:
                    messages.error(request, f"{field}: {error}")
    else:
        form = ChampionshipForm(instance=championship)
    
    return render(request, 'organizers/championship_form.html', {'form': form})

@active_organizer_required
@require_POST
def championship_delete(request, pk):
    championship = get_object_or_404(Championship, pk=pk, organizer__user=request.user)
    title = championship.title
    
    if championship.wagtail_page:
        championship.wagtail_page.delete()
    championship.delete()
    
    messages.success(request, f'Чемпионат "{title}" удалён!')
    return redirect('organizers:dashboard')


@active_organizer_required
def championship_reg_settings(request, pk):
    """Общие настройки регистрации чемпионата (документы и опции для всех этапов)."""
    from applications.models import ChampionshipDocument
    from applications.models import ChampionshipOption

    from .forms import StageDocumentForm
    from .forms import StageOptionForm

    championship = get_object_or_404(Championship, pk=pk, organizer__user=request.user)

    if request.method == 'POST':
        action = request.POST.get('action')

        if action == 'add_document':
            form = StageDocumentForm(request.POST, existing_kinds=championship.championship_documents.values_list('kind', flat=True))
            if form.is_valid():
                doc = ChampionshipDocument.objects.create(
                    championship=championship,
                    kind=form.cleaned_data['kind'],
                    name=form.cleaned_data['name'],
                    description=form.cleaned_data.get('description', ''),
                    required=form.cleaned_data.get('required', True),
                    minors_only=form.cleaned_data.get('minors_only', False),
                    has_expiry_date=form.cleaned_data.get('has_expiry_date', False),
                    order=championship.championship_documents.count(),
                )
                _sync_championship_docs_to_stages(championship)
                messages.success(request, f'Документ «{doc.name}» добавлен.')
            else:
                messages.error(request, ' '.join(e for errs in form.errors.values() for e in errs))

        elif action == 'delete_document':
            ChampionshipDocument.objects.filter(id=request.POST.get('doc_id'), championship=championship).delete()
            _sync_championship_docs_to_stages(championship)
            messages.success(request, 'Документ удалён.')

        elif action == 'add_option':
            form = StageOptionForm(request.POST)
            if form.is_valid():
                opt = ChampionshipOption.objects.create(
                    championship=championship,
                    name=form.cleaned_data['name'],
                    description=form.cleaned_data.get('description', ''),
                    price=form.cleaned_data.get('price', 0),
                    is_mandatory=form.cleaned_data.get('is_mandatory', False),
                    is_active=form.cleaned_data.get('is_active', True),
                    order=championship.championship_options.count(),
                )
                _sync_championship_opts_to_stages(championship)
                messages.success(request, f'Опция «{opt.name}» добавлена.')

        elif action == 'delete_option':
            ChampionshipOption.objects.filter(id=request.POST.get('option_id'), championship=championship).delete()
            _sync_championship_opts_to_stages(championship)
            messages.success(request, 'Опция удалена.')

        return redirect('organizers:championship_reg_settings', pk=championship.pk)

    return render(request, 'organizers/championship_reg_settings.html', {
        'championship': championship,
        'documents': championship.championship_documents.all(),
        'options': championship.championship_options.all(),
        'document_form': StageDocumentForm(),
        'option_form': StageOptionForm(),
    })


_DOC_FIELDS = ('kind', 'name', 'description', 'required', 'minors_only', 'has_expiry_date', 'order')
_OPT_FIELDS = ('name', 'description', 'price', 'is_mandatory', 'is_active', 'order')


def retire_stage_document(doc):
    """Убирает документ из этапа. Если участники уже что-то загрузили —
    не удаляет (каскад унёс бы их файлы и статусы проверки), а выключает."""
    if doc.submitted.exists():
        if doc.is_active:
            doc.is_active = False
            doc.save(update_fields=['is_active'])
    else:
        doc.delete()


def retire_stage_option(opt):
    """Убирает опцию из этапа. Выбранную в заявках не удаляет (пропали бы
    строки и суммы заявок), а делает недоступной."""
    from applications.models import ApplicationOption
    if ApplicationOption.objects.filter(option=opt).exists():
        if opt.is_active:
            opt.is_active = False
            opt.save(update_fields=['is_active'])
    else:
        opt.delete()


def _sync_to_stage(existing, sources, fields, make, retire, extra=None):
    """Приводит строки этапа к шаблонам чемпионата без удаления того, на что
    ссылаются заявки: совпавшие (по ссылке на шаблон, для старых строк — по
    названию) обновляются на месте, недостающие создаются, лишние — retire()."""
    by_source = {row.source_id: row for row in existing if row.source_id}
    by_name = {row.name.lower(): row for row in existing if not row.source_id}
    kept = set()
    for src in sources:
        row = by_source.get(src.id) or by_name.pop(src.name.lower(), None) or make()
        for f in fields:
            setattr(row, f, getattr(src, f))
        row.source = src
        for f, v in (extra or {}).items():
            setattr(row, f, v)
        row.save()
        kept.add(row.pk)
    for row in existing:
        if row.pk not in kept:
            retire(row)


def _sync_championship_docs_to_stages(championship):
    """Синхронизирует документы чемпионата со всеми будущими этапами."""
    from django.utils import timezone

    from applications.models import StageDocument
    sources = list(championship.championship_documents.all())
    for stage in championship.stages.filter(start_date__gt=timezone.now()):
        _sync_to_stage(list(stage.required_documents.all()), sources, _DOC_FIELDS,
                       lambda: StageDocument(stage=stage), retire_stage_document,
                       extra={'is_active': True})


def _sync_championship_opts_to_stages(championship):
    """Синхронизирует опции чемпионата со всеми будущими этапами."""
    from django.utils import timezone

    from applications.models import StageOption
    sources = list(championship.championship_options.all())
    for stage in championship.stages.filter(start_date__gt=timezone.now()):
        _sync_to_stage(list(stage.options.all()), sources, _OPT_FIELDS,
                       lambda: StageOption(stage=stage), retire_stage_option)


@active_organizer_required
def stage_edit(request, pk):
    from django.utils import timezone
    stage = get_object_or_404(Stage, pk=pk, championship__organizer__user=request.user)
    stage_started = stage.start_date <= timezone.now()

    LOCKED_FIELDS = ['title', 'start_date', 'end_date', 'track', 'entry_fee', 'schedule', 'stage_tyres']

    if request.method == 'POST':
        if stage_started:
            # Подменяем POST-данные: для заблокированных полей берём значения из БД
            post_data = request.POST.copy()
            for field in LOCKED_FIELDS:
                if field in post_data:
                    del post_data[field]
            form = StageForm(post_data, instance=stage)
        else:
            form = StageForm(request.POST, instance=stage)

        if form.is_valid():
            stage = form.save()
            if not stage_started:
                stage.stage_tyres.set(form.cleaned_data.get('stage_tyres') or [])
            messages.success(request, f'Этап "{stage.title}" обновлён!')
            return redirect('organizers:dashboard')
    else:
        form = StageForm(instance=stage)
        if stage_started:
            for field in LOCKED_FIELDS:
                if field in form.fields:
                    form.fields[field].widget.attrs['disabled'] = True
                    form.fields[field].required = False

    return render(request, 'organizers/stage_form.html', {
        'form': form,
        'championship': stage.championship,
        'stage': stage,
        'stage_started': stage_started,
    })
    





@active_organizer_required
@require_POST
def stage_delete(request, pk):
    stage = get_object_or_404(Stage, pk=pk, championship__organizer__user=request.user)
    title = stage.title
    stage.delete()
    messages.success(request, f'Этап "{title}" удалён!')
    next_url = request.POST.get('next', '')
    if next_url.startswith('/organizers/'):
        return redirect(next_url)
    return redirect('organizers:dashboard')


@active_organizer_required
def stage_settings(request, pk):
    """Настройка регистрации этапа: документы, доп. опции, зарезервированные номера"""
    from django.utils import timezone

    from applications.models import StageDocument
    from applications.models import StageOption

    from .forms import StageDocumentForm
    from .forms import StageOptionForm
    stage = get_object_or_404(Stage, pk=pk, championship__organizer__user=request.user)
    stage_started = stage.start_date <= timezone.now()

    if request.method == 'POST':
        action = request.POST.get('action')

        if action == 'add_document':
            form = StageDocumentForm(request.POST, existing_kinds=stage.required_documents.filter(
                is_active=True).values_list('kind', flat=True))
            if form.is_valid():
                doc = form.save(commit=False)
                doc.stage = stage
                doc.order = stage.required_documents.count()
                doc.save()
                messages.success(request, f'Документ «{doc.name}» добавлен.')
            else:
                messages.error(request, ' '.join(e for errs in form.errors.values() for e in errs))
            return redirect('organizers:stage_settings', pk=stage.id)

        if action == 'delete_document':
            if stage_started:
                messages.error(request, 'Нельзя удалять документы после начала этапа.')
            else:
                doc = StageDocument.objects.filter(id=request.POST.get('doc_id'), stage=stage).first()
                if doc:
                    retire_stage_document(doc)
                messages.success(request, 'Документ удалён.')
            return redirect('organizers:stage_settings', pk=stage.id)

        if action == 'add_option':
            form = StageOptionForm(request.POST)
            if form.is_valid():
                opt = form.save(commit=False)
                opt.stage = stage
                opt.order = stage.options.count()
                opt.save()
                messages.success(request, f'Опция «{opt.name}» добавлена.')
            return redirect('organizers:stage_settings', pk=stage.id)

        if action == 'delete_option':
            opt = StageOption.objects.filter(id=request.POST.get('option_id'), stage=stage).first()
            if opt:
                retire_stage_option(opt)
            messages.success(request, 'Опция удалена.')
            return redirect('organizers:stage_settings', pk=stage.id)

        if action == 'save_reserved':
            raw = request.POST.get('reserved_numbers', '')
            numbers = []
            for part in raw.replace(';', ',').split(','):
                part = part.strip()
                if part.isdigit():
                    numbers.append(int(part))
            stage.reserved_start_numbers = sorted(set(numbers))
            stage.save(update_fields=['reserved_start_numbers'])
            messages.success(request, 'Зарезервированные номера сохранены.')
            return redirect('organizers:stage_settings', pk=stage.id)

    return render(request, 'organizers/stage_settings.html', {
        'stage': stage,
        'documents': stage.required_documents.filter(is_active=True),
        'options': stage.options.all(),
        'document_form': StageDocumentForm(),
        'option_form': StageOptionForm(),
        'reserved_str': ', '.join(str(n) for n in (stage.reserved_start_numbers or [])),
        'stage_started': stage_started,
    })


@active_organizer_required
def stage_registrations(request, stage_id):
    """Список заявок на этап (только для организатора)."""
    from applications.models import Application

    from .models import Stage
    stage = get_object_or_404(Stage, pk=stage_id, championship__organizer__user=request.user)

    # Черновики (мастер не пройден) организатору не показываем — только их число: они
    # держат стартовые номера. Отозванные — отдельным списком.
    drafts_count = Application.objects.filter(stage=stage, status='draft').count()
    withdrawn = (Application.objects.filter(stage=stage, status='cancelled', withdrawn_at__isnull=False)
                 .select_related('race_class', 'pilot').order_by('-withdrawn_at'))
    applications = Application.objects.filter(stage=stage).exclude(
        status__in=['cancelled', 'draft']
    ).select_related('race_class', 'pilot', 'pilot__driver', 'payment', 'team_entry__team').prefetch_related(
        'documents__stage_document'
    ).order_by('race_class__sort_order', 'race_class__name', 'start_number', 'created_at')
    # Заявки команд: фильтр по команде (?team=<id>) и список команд с числом пилотов.
    from django.db.models import Count
    team_filters = list(applications.filter(team_entry__isnull=False)
                        .values('team_entry__team_id', 'team_entry__team__name')
                        .annotate(n=Count('id')).order_by('team_entry__team__name'))
    team_id = request.GET.get('team', '')
    if team_id.isdigit():
        applications = applications.filter(team_entry__team_id=team_id)

    by_class = {}
    for app in applications:
        # Считаем готовность документов
        docs = list(app.documents.all())
        app.docs_total = len(docs)
        app.docs_verified = sum(1 for d in docs if d.status == 'verified')
        app.docs_missing = sum(1 for d in docs if d.status in ('pending', 'rejected') and d.stage_document.required)
        cls_name = app.race_class.name if app.race_class else 'Без класса'
        by_class.setdefault(cls_name, []).append(app)

    settings_obj = OrganizerSettings.objects.first()
    payments_enabled = settings_obj.payments_enabled if settings_obj else False

    return render(request, 'organizers/stage_registrations.html', {
        'stage': stage,
        'by_class': by_class,
        'total': applications.count(),
        'pending_count': applications.filter(status='submitted').count(),
        'drafts_count': drafts_count,
        'withdrawn': withdrawn,
        'payments_enabled': payments_enabled,
        'team_filters': team_filters,
        'team_id': int(team_id) if team_id.isdigit() else None,
    })


@active_organizer_required
def stage_numbers(request, stage_id):

    from .models import Stage

    stage = get_object_or_404(Stage, pk=stage_id, championship__organizer__user=request.user)

    applications = stage.active_applications().filter(
        start_number__isnull=False
    ).select_related('race_class', 'pilot', 'pilot__driver')

    # Приоритет активной заявки при совпадении номера
    numbers_map = {}
    STATUS_PRIORITY = {'confirmed': 0, 'submitted': 1, 'draft': 2}
    for app in applications:
        n = app.start_number
        if n not in numbers_map or STATUS_PRIORITY.get(app.status, 9) < STATUS_PRIORITY.get(numbers_map[n].status, 9):
            numbers_map[n] = app

    # Если у «только УТС» свой формат номеров — две сетки, иначе одна общая.
    from applications.models import Application as _A
    if stage.separate_training_numbers():
        sections = [('Этап и «УТС + этап»', stage.number_range(_A.PARTICIPATION_RACE)),
                    ('Только УТС', stage.number_range(_A.PARTICIPATION_TRAINING))]
    else:
        sections = [(None, stage.number_range())]
    all_numbers = [n for _, rng in sections for n in rng]

    reserved = set(stage.reserved_start_numbers or [])

    grids = [{
        'title': title,
        'cells': [{'number': n, 'app': numbers_map.get(n), 'reserved': n in reserved and n not in numbers_map}
                  for n in rng],
    } for title, rng in sections]

    total_taken = len(numbers_map)
    total_reserved = len([n for n in reserved if n not in numbers_map])
    total_free = len(all_numbers) - total_taken - total_reserved

    return render(request, 'organizers/stage_numbers.html', {
        'stage': stage,
        'grids': grids,
        'total_all': len(all_numbers),
        'total_taken': total_taken,
        'total_free': total_free,
    })


@active_organizer_required
def reassign_number(request, stage_id):
    from django.http import JsonResponse

    from applications.models import Application

    from .models import Stage

    if request.method != 'POST':
        return JsonResponse({'success': False, 'error': 'Method not allowed'}, status=405)

    stage = get_object_or_404(Stage, pk=stage_id, championship__organizer__user=request.user)

    app_id = request.POST.get('app_id')
    new_number = request.POST.get('new_number')

    try:
        new_number = int(new_number)
    except (TypeError, ValueError):
        return JsonResponse({'success': False, 'error': 'Некорректный номер'})

    app = get_object_or_404(Application, pk=app_id, stage=stage)

    # Те же правила, что при подаче заявки (Stage.get_available_numbers):
    # номер занят только внутри своего класса и только активной заявкой.
    taken = set(
        stage.active_applications().filter(start_number__isnull=False, race_class=app.race_class)
        .exclude(pk=app.pk)
        .values_list('start_number', flat=True)
    )
    reserved = set(stage.reserved_start_numbers or [])

    if new_number in taken or new_number in reserved:
        return JsonResponse({'success': False, 'error': 'Номер занят или зарезервирован'})

    rng = stage.number_range(app.participation)
    if new_number not in rng:
        return JsonResponse({'success': False, 'error': f'Номер вне диапазона {rng.start}–{rng.stop - 1}'})

    app.start_number = new_number
    app.save()
    return JsonResponse({'success': True, 'new_number': new_number})


@active_organizer_required
def stage_finance(request, stage_id):

    from applications.models import Application

    from .models import Stage

    settings_obj = OrganizerSettings.objects.first()
    if not (settings_obj and settings_obj.payments_enabled):
        messages.error(request, 'Финансовый модуль отключён.')
        return redirect('organizers:dashboard')

    stage = get_object_or_404(Stage, pk=stage_id, championship__organizer__user=request.user)

    apps = Application.objects.filter(stage=stage).exclude(
        status__in=['cancelled', 'draft']
    ).select_related('race_class', 'pilot', 'pilot__driver', 'payment').prefetch_related('selected_options')

    # Считаем итог по каждой заявке
    rows = []
    total_expected = 0
    total_confirmed = 0
    total_pending = 0
    total_rejected_amount = 0

    for app in apps:
        options_total = sum(o.price_at_time for o in app.selected_options.all())
        app_total = app.entry_fee_amount + options_total

        try:
            pay = app.payment
            pay_status = pay.status
            pay_amount = pay.amount
        except Exception:
            pay = None
            pay_status = 'pending'
            pay_amount = app_total

        rows.append({
            'app': app,
            'options_total': options_total,
            'app_total': app_total,
            'pay': pay,
            'pay_status': pay_status,
            'pay_amount': pay_amount,
        })

        total_expected += app_total
        if pay_status == 'verified':
            total_confirmed += pay_amount
        elif pay_status in ('pending', 'uploaded'):
            total_pending += app_total
        elif pay_status == 'rejected':
            total_rejected_amount += app_total

    # Сводка по классам
    by_class = {}
    for row in rows:
        cls = row['app'].race_class.name if row['app'].race_class else 'Без класса'
        if cls not in by_class:
            by_class[cls] = {'count': 0, 'expected': 0, 'confirmed': 0}
        by_class[cls]['count'] += 1
        by_class[cls]['expected'] += row['app_total']
        if row['pay_status'] == 'verified':
            by_class[cls]['confirmed'] += row['pay_amount']

    return render(request, 'organizers/stage_finance.html', {
        'stage': stage,
        'rows': rows,
        'by_class': by_class,
        'total_expected': total_expected,
        'total_confirmed': total_confirmed,
        'total_pending': total_pending,
        'total_rejected_amount': total_rejected_amount,
        'total_apps': len(rows),
    })


@active_organizer_required
@require_POST
def championship_toggle_publish(request, pk):
    championship = get_object_or_404(Championship, pk=pk, organizer__user=request.user)
    championship.is_published = not championship.is_published
    championship.save()
    next_url = request.POST.get('next', '')
    if next_url.startswith('/organizers/'):
        return redirect(next_url)
    return redirect('organizers:dashboard')


@active_organizer_required
@require_POST
def stage_toggle_publish(request, pk):
    stage = get_object_or_404(Stage, pk=pk, championship__organizer__user=request.user)
    stage.is_published = not stage.is_published
    stage.save()

    # Авто-каскад: обновляем статус чемпионата
    championship = stage.championship
    all_stages = championship.stages.all()
    total = all_stages.count()
    published_count = all_stages.filter(is_published=True).count()

    if total == 1:
        # Единственный этап — чемпионат повторяет его статус
        championship.is_published = stage.is_published
        championship.save()
    elif published_count == 0:
        # Все этапы — черновики → чемпионат тоже черновик
        championship.is_published = False
        championship.save()
    elif not championship.is_published and published_count > 0:
        # Есть опубликованные этапы → авто-публикуем чемпионат
        championship.is_published = True
        championship.save()

    next_url = request.POST.get('next', '')
    if next_url.startswith('/organizers/'):
        return redirect(next_url)
    return redirect('organizers:dashboard')


@active_organizer_required
def championship_set_color(request, pk):
    import re
    championship = get_object_or_404(Championship, pk=pk, organizer__user=request.user)
    if request.method == 'POST':
        color = request.POST.get('color', '#ffc107')
        if re.match(r'^#[0-9a-fA-F]{6}$', color):
            championship.color = color
            championship.save()
    return redirect('organizers:championship_detail', pk=championship.pk)
