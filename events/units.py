from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass

from django.shortcuts import redirect as django_redirect
from django.urls import reverse as django_reverse


@dataclass(frozen=True)
class SchedulingUnit:
    slug: str
    name: str
    description: str
    full_name: str

    @property
    def namespace(self):
        return 'events' if self.slug == DEFAULT_UNIT else self.slug

    @property
    def flies_aircraft(self):
        return self.slug not in ('mals-12', 'mwss-171')


DEFAULT_UNIT = 'vmfa-242'
ALL_SCHEDULING_UNITS = (
    SchedulingUnit('mwss-171', 'MWSS-171', 'Support Squadron', 'MARINE WING SUPPORT SQUADRON 171'),
    SchedulingUnit('mals-12', 'MALS-12', 'Logistics Squadron', 'MARINE AVIATION LOGISTICS SQUADRON 12'),
    SchedulingUnit('vmfa-121', 'VMFA-121', 'Fighter Attack Squadron', 'MARINE FIGHTER ATTACK SQUADRON 121'),
    SchedulingUnit('vmfa-242', 'VMFA-242', 'Fighter Attack Squadron', 'MARINE FIGHTER ATTACK SQUADRON 242'),
    SchedulingUnit('vmgr-152', 'VMGR-152', 'Aerial Refueler Transport Squadron', 'MARINE AERIAL REFUELER TRANSPORT SQUADRON 152'),
)
SCHEDULING_UNITS = tuple(unit for unit in ALL_SCHEDULING_UNITS if unit.slug in ('vmfa-121', 'vmfa-242'))
# Retain historical unit identifiers for stored schedules and account records.
UNITS_BY_SLUG = {unit.slug: unit for unit in ALL_SCHEDULING_UNITS}
UNIT_CHOICES = tuple((unit.slug, unit.name) for unit in ALL_SCHEDULING_UNITS)
ACTIVE_UNIT_CHOICES = tuple((unit.slug, unit.name) for unit in SCHEDULING_UNITS)
_current_unit = ContextVar('scheduling_unit', default=DEFAULT_UNIT)


def current_unit_slug():
    return _current_unit.get()


def current_unit():
    return UNITS_BY_SLUG[current_unit_slug()]


@contextmanager
def unit_scope(slug):
    if slug not in UNITS_BY_SLUG:
        raise ValueError('Unknown scheduling unit.')
    token = _current_unit.set(slug)
    try:
        yield
    finally:
        _current_unit.reset(token)


def reverse(viewname, *args, **kwargs):
    if isinstance(viewname, str) and viewname.startswith('events:'):
        kwargs.setdefault('current_app', current_unit().namespace)
    return django_reverse(viewname, *args, **kwargs)


def redirect(to, *args, **kwargs):
    if isinstance(to, str) and to.startswith('events:'):
        to = reverse(to, args=args, kwargs=kwargs)
        return django_redirect(to)
    return django_redirect(to, *args, **kwargs)
