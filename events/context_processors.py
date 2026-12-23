from urllib.parse import urlencode

from django.urls import reverse

from .units import SCHEDULING_UNITS, current_unit


def scheduling_units(request):
    unit = current_unit()
    match = request.resolver_match
    page = match.url_name if match and match.app_name == 'events' and not match.args and not match.kwargs else 'home'
    dates = {key: request.GET[key] for key in ('week', 'month') if key in request.GET}
    query = '?' + urlencode(dates) if dates else ''
    choices = []
    for choice in SCHEDULING_UNITS:
        choice_page = 'home' if not choice.flies_aircraft and (
            page.startswith('maintenance-') or page == 'weekly-summary'
        ) else page
        choices.append({
            'name': choice.name,
            'description': choice.description,
            'url': reverse(f'{choice.namespace}:{choice_page}') + query,
            'active': choice.slug == unit.slug,
        })
    return {
        'can_manage_unit': getattr(request, 'can_manage_unit', False),
        'scheduling_unit': unit,
        'scheduling_units': choices,
        'unit_month_url': reverse(f'{unit.namespace}:month'),
        'unit_week_url': reverse(f'{unit.namespace}:home'),
        'unit_links_url': reverse(f'{unit.namespace}:links'),
        'unit_mx_url': reverse(f'{unit.namespace}:maintenance-control') if unit.flies_aircraft else None,
    }
