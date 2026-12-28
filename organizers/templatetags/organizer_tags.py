from django import template


register = template.Library()


@register.filter
def dict_get(d, key):
    return d.get(key, [])


@register.simple_tag
def organizer_settings():
    from organizers.models import OrganizerSettings
    return OrganizerSettings.objects.first()


@register.inclusion_tag('organizers/includes/sidebar.html', takes_context=True)
def organizer_sidebar(context):
    from applications.models import Application

    from organizers.models import Championship
    from organizers.models import OrganizerSettings

    request = context.get('request')
    user = getattr(request, 'user', None)
    profile = getattr(user, 'organizer_profile', None) if user and user.is_authenticated else None
    championships_count = 0
    new_applications_total = 0
    if profile is not None:
        championships_count = Championship.objects.filter(organizer=profile).count()
        new_applications_total = Application.objects.filter(
            stage__championship__organizer=profile,
            status='submitted',
        ).count()

    url_name = getattr(getattr(request, 'resolver_match', None), 'url_name', '')
    active_section = context.get('cabinet_section') or ('overview' if url_name == 'dashboard' else 'events')
    settings_obj = OrganizerSettings.objects.first()
    return {
        'request': request,
        'active_section': active_section,
        'championships_count': championships_count,
        'new_applications_total': new_applications_total,
        'support_email': settings_obj.support_email if settings_obj else '',
        'support_phone': settings_obj.support_phone if settings_obj else '',
        'payments_enabled': settings_obj.payments_enabled if settings_obj else False,
    }
