"""Страницы кабинета команды: профиль, состав, сотрудники и заявки на этапы.

Обзор остаётся в teams.views.dashboard. Новые страницы используют общий
каркас teams/cabinet_base.html и сохраняют существующие формы и POST-действия.
"""
from datetime import timedelta

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db.models import Max
from django.shortcuts import redirect
from django.shortcuts import render
from django.utils import timezone
from wagtail.images.models import Image

from website.models import Driver
from website.models import RaceClass
from website.models import RaceResult
from website.models import TeamMembership
from website.models import TeamStaff
from website.models import TeamStaffMembership
from website.services.team_access import confirmed_driver_ids

from .models import TeamInvitation
from .models import TeamJoinRequest
from .models import TeamManager
from .views import TeamForm
from .views import TeamSocialLinkFormSet
from .views import _manager_team
from .views import has_registrable_stages


def _cabinet_context(request, active_section):
    """Возвращает контекст оболочки или None, если команда не выбрана."""
    manager = _manager_team(request, request.POST.get('team_id') or request.GET.get('team'))
    if not manager:
        return None
    manager_teams = list(TeamManager.objects
                         .filter(user=request.user, is_active=True)
                         .select_related('team').order_by('team__name'))
    return {
        'team': manager.team,
        'active_section': active_section,
        'manager_teams': [m.team for m in manager_teams] if len(manager_teams) > 1 else [],
    }


def _driver_classes(team):
    """Пилоты команды с классами и признаком подтверждённого доступа."""
    operational_driver_ids = confirmed_driver_ids([team.id])
    drivers = Driver.objects.filter(
        team_memberships__team=team,
        team_memberships__is_active=True,
    ).distinct().order_by('last_name')

    driver_classes = []
    drivers_with_results = set()
    for driver in drivers:
        six_months_ago = timezone.now() - timedelta(days=180)
        classes_with_dates = RaceResult.objects.filter(
            team=team,
            driver=driver,
            group__page__last_published_at__gte=six_months_ago,
        ).values('group__race_class__name').annotate(
            last_date=Max('group__page__last_published_at')
        ).order_by('-last_date')
        for item in classes_with_dates:
            driver_classes.append({
                'driver': driver,
                'class_name': item['group__race_class__name'],
                'last_date': item['last_date'],
                'confirmed': driver.id in operational_driver_ids,
            })
            drivers_with_results.add(driver.id)

    driver_classes.sort(key=lambda x: x['last_date'], reverse=True)
    for driver in drivers:
        if driver.id not in drivers_with_results:
            membership = (TeamMembership.objects
                          .filter(driver=driver, team=team, is_active=True)
                          .select_related('race_class').first())
            class_name = membership.race_class.name if membership and membership.race_class else '—'
            driver_classes.append({
                'driver': driver,
                'class_name': class_name,
                'last_date': timezone.now(),
                'confirmed': driver.id in operational_driver_ids,
            })
    return drivers, driver_classes, operational_driver_ids


def _invite_drivers(request):
    """Пилоты, которых можно пригласить, с учётом демо-режима."""
    from accounts.models import DriverClaim

    is_demo_team = request.user.email.startswith('demo_team_')
    if is_demo_team:
        demo_driver_ids = DriverClaim.objects.filter(
            user__email__startswith='demo_pilot_', status='approved'
        ).values_list('driver_id', flat=True)
        all_drivers = Driver.objects.filter(id__in=demo_driver_ids).order_by('last_name')
    else:
        demo_driver_ids = DriverClaim.objects.filter(
            user__email__startswith='demo_pilot_'
        ).values_list('driver_id', flat=True)
        all_drivers = Driver.objects.exclude(id__in=demo_driver_ids).order_by('last_name')
    return all_drivers, is_demo_team


def _staff_list(team):
    staff_members = TeamStaff.objects.filter(
        team_memberships__team=team,
        team_memberships__is_active=True,
    ).distinct().order_by('last_name', 'first_name')
    result = []
    for staff in staff_members:
        membership = TeamStaffMembership.objects.filter(
            staff=staff, team=team, is_active=True
        ).first()
        result.append({'staff': staff, 'membership': membership})
    return result


def _stage_entries(team):
    from applications.models import TeamStageEntry

    result = []
    for entry in (TeamStageEntry.objects.filter(team=team)
                  .select_related('stage__championship')
                  .order_by('-stage__start_date')[:20]):
        apps = list(entry.applications.exclude(status='cancelled').values_list('status', flat=True))
        result.append({
            'entry': entry,
            'total': len(apps),
            'drafts': apps.count('draft'),
            'confirmed': apps.count('confirmed'),
            'rejected': apps.count('rejected'),
        })
    return result


@login_required
def profile(request):
    """Профиль команды: логотип, описание, руководитель и соцсети."""
    ctx = _cabinet_context(request, 'profile')
    if not ctx:
        return redirect('teams:dashboard')

    team = ctx['team']
    form = TeamForm(instance=team)
    formset = TeamSocialLinkFormSet(instance=team)

    if request.method == 'POST':
        form = TeamForm(request.POST, request.FILES, instance=team)
        formset = TeamSocialLinkFormSet(request.POST, instance=team)
        if form.is_valid() and formset.is_valid():
            team = form.save()

            if request.POST.get('delete_logo') == 'true':
                team.logo = None
                team.save()
            elif 'logo_upload' in request.FILES:
                logo_image = Image.objects.create(
                    title=f"Логотип {team.name}",
                    file=request.FILES['logo_upload'],
                )
                team.logo = logo_image
                team.save()

            if request.POST.get('delete_manager_photo') == 'true':
                team.manager_photo = None
                team.save()
            elif 'manager_photo_upload' in request.FILES:
                photo_image = Image.objects.create(
                    title=f"Фото руководителя {team.manager_name or team.name}",
                    file=request.FILES['manager_photo_upload'],
                )
                team.manager_photo = photo_image
                team.save()

            formset.save()
            messages.success(request, 'Информация обновлена')
            return redirect('teams:profile')
        messages.error(request, f'Ошибка в форме: {form.errors}')

    ctx.update({'form': form, 'formset': formset})
    return render(request, 'teams/profile.html', ctx)


@login_required
def roster(request):
    """Состав команды, приглашения и заявки на вступление."""
    ctx = _cabinet_context(request, 'roster')
    if not ctx:
        return redirect('teams:dashboard')

    team = ctx['team']
    drivers, driver_classes, operational_driver_ids = _driver_classes(team)
    pending_requests = list(TeamJoinRequest.objects.filter(
        team=team, status='pending'
    ).select_related('driver'))
    pending_invitations = list(TeamInvitation.objects.filter(
        team=team, status='pending'
    ).select_related('driver', 'race_class'))
    all_drivers, is_demo_team = _invite_drivers(request)

    ctx.update({
        'driver_classes': driver_classes,
        'drivers_count': drivers.count(),
        'unconfirmed_count': sum(1 for d in drivers if d.id not in operational_driver_ids),
        'pending_requests': pending_requests,
        'pending_invitations': pending_invitations,
        'new_requests_count': len(pending_requests),
        'invitations_count': len(pending_invitations),
        'all_drivers': all_drivers,
        'is_demo_team': is_demo_team,
        'race_classes': RaceClass.objects.all(),
    })
    return render(request, 'teams/roster.html', ctx)


@login_required
def staff(request):
    """Сотрудники команды."""
    ctx = _cabinet_context(request, 'staff')
    if not ctx:
        return redirect('teams:dashboard')

    team = ctx['team']
    staff_members = _staff_list(team)
    ctx.update({
        'staff_members': staff_members,
        'staff_count': len(staff_members),
        'all_staff': TeamStaff.objects.all().order_by('last_name', 'first_name'),
    })
    return render(request, 'teams/staff.html', ctx)


@login_required
def entries(request):
    """Заявки команды на этапы."""
    ctx = _cabinet_context(request, 'entries')
    if not ctx:
        return redirect('teams:dashboard')

    stage_entries = _stage_entries(ctx['team'])
    ctx.update({
        'stage_entries': stage_entries,
        'stage_entries_count': len(stage_entries),
        'has_registrable_stages': has_registrable_stages(),
    })
    return render(request, 'teams/entries.html', ctx)
