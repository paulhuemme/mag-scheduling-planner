import calendar
import json
import math
import re
import uuid
from datetime import datetime, time, timedelta, timezone as dt_timezone
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from accounts.permissions import can_manage_unit
from django.core.exceptions import ValidationError
from django.core import signing
from django.core.validators import validate_email
from django.db import IntegrityError, transaction
from django.db.models import Count, Prefetch, Q
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, render
from django.utils import timezone
from django.utils.dateparse import parse_date, parse_datetime
from django.views import View
from django.views.decorators.http import require_POST
from django.views.decorators.cache import never_cache
from django.utils.decorators import method_decorator
from django.template.loader import render_to_string

from .units import current_unit, redirect, reverse, unit_scope
from .recurrence import ScheduleRecurrenceForm, ensure_recurring_template_assignments, save_recurrence, serialize_recurrence

from .forms import (
    AirspaceRosterForm,
    AirspaceSubSelectionForm,
    BattleRhythmMeetingForm,
    CurrencyRuleForm,
    EventForm,
    ExternalAgencyForm,
    ExternalAgencyStatusForm,
    MaintenancePlanTemplateForm,
    MaintenancePlanCategoryForm,
    MonthlyFlightFlowForm,
    MonthlyFlowPresetForm,
    MonthlyNodeCategoryForm,
    PersonnelCategoryForm,
    PersonnelForm,
    PersonnelQualificationForm,
    PersonnelSubCategoryForm,
    PilotRosterForm,
    PilotQualificationForm,
    RosterEventForm,
    ScheduleCodeRosterForm,
    WebsiteLinkForm,
    SCLConfigurationForm,
    SimulatorSpinsForm,
    FlightClearanceForm,
)
from .models import WebsiteLink, SCLConfiguration, SimulatorSpins, FlightClearance, CurrencyPolicy
from .models import PilotQualification
from .models import flight_code_sort_key
from .models import AirspaceSubSelection, CurrencyRule, DefaultMeeting, Event, ExternalAgency, ExternalAgencyStatus, MaintenanceAircraft, MaintenanceAircraftDailyStatus, MaintenancePlanCategory, MaintenancePlanNode, MaintenancePlanTemplate, MonthlyFlightFlow, MonthlyFlowPreset, MonthlyNodeCategory, Personnel, PersonnelCategory, PersonnelQualification, PersonnelSubCategory, Pilot, RosterEvent, RosterEventMember, ScheduleAssignment, ScheduleCode, WorkingFlightScheduleCell
from .sbtp import format_sbtp_minutes
from .schedule_docx import (
    airspace_for_group,
    assignment_time_range,
    build_daily_schedule_docx,
    clean_notes,
    code_label,
    flight_code_label,
    group_assignments,
    group_time_range,
    get_meeting_override_ids,
    notes_for_group,
    people_for_assignment,
    people_for_group,
    route_for_group,
    time_range,
)
from pilots.services import fetch_hourly_forecast, fetch_station_info, get_airfield_coordinates, get_airfield_record, get_tafs, normalize_airport

if not hasattr(ScheduleCode, 'DUTY'):
    ScheduleCode.DUTY = 'duty'
if not hasattr(ScheduleCode, 'SNIV'):
    ScheduleCode.SNIV = 'sniv'
if not hasattr(ScheduleCode, 'MX'):
    ScheduleCode.MX = 'mx'
if not hasattr(ScheduleCode, 'S2'):
    ScheduleCode.S2 = 's2'
if not hasattr(ScheduleCode, 'S4'):
    ScheduleCode.S4 = 's4'
if not hasattr(ScheduleCode, 'S5'):
    ScheduleCode.S5 = 's5'
if not hasattr(ScheduleCode, 'S6'):
    ScheduleCode.S6 = 's6'

try:
    from .models import FlightAirportLocation
except ImportError:
    FlightAirportLocation = None


def ensure_schedule_assignment_compatibility():
    defaults = {
        'EXTERNAL_AGENCY': 'external_agency',
        'STACKED': 'stacked',
        'OVERLAY': 'overlay',
        'WEATHER_SUN': 'sun',
        'WEATHER_PARTLY_SUNNY': 'partly_sunny',
        'WEATHER_CLOUDY': 'cloudy',
        'WEATHER_RAIN': 'rain',
        'WEATHER_THUNDERSTORMS': 'thunderstorms',
        'WEATHER_FOG': 'fog',
        'MAINTENANCE': 'maintenance',
        'ROSTER': 'roster',
        'AIRSPACE_UNRESERVED': 'unreserved',
        'AIRSPACE_RESERVED': 'reserved',
        'AIRSPACE_APPROVED': 'approved',
        'WEATHER_CHOICES': (
            ('', 'No icon'),
            ('sun', 'Sunny'),
            ('partly_sunny', 'Partly Sunny'),
            ('cloudy', 'Cloudy'),
            ('rain', 'Rain / Clouds'),
            ('thunderstorms', 'Thunderstorms'),
            ('fog', 'Fog / Low Visibility'),
        ),
        'AIRSPACE_STATUS_CHOICES': (
            ('unreserved', 'Unreserved'),
            ('reserved', 'Reserved'),
            ('approved', 'Approved'),
        ),
    }
    for name, value in defaults.items():
        if not hasattr(ScheduleAssignment, name):
            setattr(ScheduleAssignment, name, value)


ensure_schedule_assignment_compatibility()

NOTE_NODE_TITLE = 'Notes'
NOTE_NODE_MARKER = '[NOTE_NODE]'
NOTE_NODE_COLOR = '#f0c04c'

try:
    from .forms import FlightAirportLocationForm
except ImportError:
    from django import forms

    if FlightAirportLocation:
        class FlightAirportLocationForm(forms.ModelForm):
            class Meta:
                model = FlightAirportLocation
                fields = ('icao', 'name', 'is_active', 'order')
                labels = {
                    'icao': 'Airport ICAO',
                }
                widgets = {
                    'icao': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'RJOI'}),
                    'name': forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'MCAS Iwakuni'}),
                    'is_active': forms.CheckboxInput(attrs={'class': 'form-check-input'}),
                    'order': forms.NumberInput(attrs={'class': 'form-control', 'min': 0}),
                }

            def clean_icao(self):
                return self.cleaned_data.get('icao', '').strip().upper()
    else:
        class FlightAirportLocationForm(forms.Form):
            icao = forms.CharField(
                label='Airport ICAO',
                widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'RJOI'}),
            )
            name = forms.CharField(widget=forms.TextInput(attrs={'class': 'form-control', 'placeholder': 'MCAS Iwakuni'}))
            is_active = forms.BooleanField(required=False, initial=True, widget=forms.CheckboxInput(attrs={'class': 'form-check-input'}))
            order = forms.IntegerField(min_value=0, initial=0, widget=forms.NumberInput(attrs={'class': 'form-control', 'min': 0}))

            def __init__(self, *args, **kwargs):
                kwargs.pop('instance', None)
                super().__init__(*args, **kwargs)

            def clean_icao(self):
                return self.cleaned_data.get('icao', '').strip().upper()

            def save(self, *args, **kwargs):
                raise RuntimeError('Flight airport locations require the FlightAirportLocation model.')


SCHEDULE_START_HOUR = 5
SCHEDULE_END_HOUR = 24
SLOT_MINUTES = 15
DEFAULT_SCHEDULE_SLOT_WIDTH = 34
NIGHT_CREW_DAY_BUFFER_MINUTES = 30
DEFAULT_MONTHLY_WAVE_PLAN = '4 pit 4 pit 4'
MONTHLY_EXTERNAL_ASSIGNMENT_PREFIX = 'MONTHLY_EXTERNAL_FLOW:'
MONTHLY_FLOW_ASSIGNMENT_PREFIX = 'MONTHLY_FLOW_FLIGHT:'
ROSTER_EVENT_ASSIGNMENT_PREFIX = 'ROSTER_EVENT:'
LEAD_REHACK_CODE_PREFIX = 'LEAD_REHACK_CODE:'
SECTION_LEAD_REHACK_CODE = '6117'
DIVISION_LEAD_REHACK_CODE = '6118'
NEXT_DAY_GDO_SDO_DUTY_CODES = ('GDO', 'SDO')
PILOT_ROSTER_CATEGORY_KEY = 'pilots'
PILOT_ROSTER_CATEGORY_NAME = 'Pilots'
PILOT_ROSTER_CATEGORY_COLOR = '#f0c04c'
S4_DASHBOARD_LANE = 'roster_s_4'
S_SHOP_CODE_TYPES = {
    'S-2': ScheduleCode.S2,
    'S-4': ScheduleCode.S4,
    'S-5': ScheduleCode.S5,
    'S-6': ScheduleCode.S6,
}
S_SHOP_CODE_TYPE_VALUES = tuple(S_SHOP_CODE_TYPES.values())
S_SHOP_CODE_LABELS = {
    ScheduleCode.S2: 'S-2',
    ScheduleCode.S4: 'S-4',
    ScheduleCode.S5: 'S-5',
    ScheduleCode.S6: 'S-6',
}
S_SHOP_DASHBOARD_LANES = {
    'S-2': 'roster_s_2',
    'S-4': S4_DASHBOARD_LANE,
    'S-5': 'roster_s_5',
    'S-6': 'roster_s_6',
}
S_SHOP_SECTIONS = {
    code_type: shop_name.lower().replace('-', '')
    for shop_name, code_type in S_SHOP_CODE_TYPES.items()
}
S_SHOP_SECTION_CODE_TYPES = {
    section: code_type
    for code_type, section in S_SHOP_SECTIONS.items()
}
S3_DASHBOARD_LANES = (
    ScheduleAssignment.PLANNED_FLOW,
    ScheduleAssignment.AIRSPACE,
    ScheduleAssignment.FLIGHTS,
    ScheduleAssignment.MAINTENANCE,
    ScheduleAssignment.SIMULATOR,
    ScheduleAssignment.MEETING,
)
SCHEDULE_LANES = [
    (ScheduleAssignment.PLANNED_FLOW, 'Duties and Snivs'),
    (ScheduleAssignment.AIRSPACE, 'Airspace'),
    (ScheduleAssignment.FLIGHTS, 'Flights'),
    (ScheduleAssignment.MAINTENANCE, 'Maintenance'),
    (ScheduleAssignment.SIMULATOR, 'Simulator'),
    (ScheduleAssignment.MEETING, 'Meeting'),
    (ScheduleAssignment.ROSTER, 'S-1'),
    (S_SHOP_DASHBOARD_LANES['S-2'], 'S-2'),
    (S4_DASHBOARD_LANE, 'S-4'),
    (S_SHOP_DASHBOARD_LANES['S-5'], 'S-5'),
    (S_SHOP_DASHBOARD_LANES['S-6'], 'S-6'),
]
SUPPORT_SCHEDULE_LANES = [
    (ScheduleAssignment.ROSTER, 'S-1'),
    (S_SHOP_DASHBOARD_LANES['S-2'], 'S-2'),
    ('roster_s_3', 'S-3'),
    (S4_DASHBOARD_LANE, 'S-4'),
    (S_SHOP_DASHBOARD_LANES['S-5'], 'S-5'),
    (S_SHOP_DASHBOARD_LANES['S-6'], 'S-6'),
]


def get_schedule_lanes():
    return SCHEDULE_LANES if current_unit().flies_aircraft else SUPPORT_SCHEDULE_LANES


WORKING_SCHEDULE_COLUMNS = {
    WorkingFlightScheduleCell.PILOTS: (
        ('pilot', 'Pilot'),
        ('scheduled', 'Scheduled'),
        ('flight_time', 'Flight Time'),
        ('sim_events', 'Sim Events'),
        ('notes', 'Notes'),
    ),
    WorkingFlightScheduleCell.DUTIES: (
        ('type', 'Type'),
        ('name', 'Name'),
        ('code', 'Code'),
        ('time', 'Time'),
        ('notes', 'Notes'),
    ),
    WorkingFlightScheduleCell.AIRSPACE: (
        ('airspace', 'Airspace'),
        ('options', 'Options'),
        ('status', 'Status'),
        ('time', 'Time'),
        ('notes', 'Notes'),
    ),
    WorkingFlightScheduleCell.FLIGHTS: (
        ('aircraft', 'Aircraft'),
        ('event', 'Event'),
        ('callsign', 'C/S'),
        ('brief', 'BRF'),
        ('etd_eta', 'ETD/ETA'),
        ('route', 'ICAO/ICAO'),
        ('crew', 'Crew'),
        ('tr', 'T&R'),
        ('tmr', 'TMR'),
        ('mission', 'MSN'),
        ('sbtp', 'SBTP'),
        ('clearance', 'Clearance'),
        ('tac', 'TAC'),
        ('note_references', 'Notes'),
        ('scl', 'SCL'),
        ('range', 'Range'),
        ('madl', 'MADL'),
        ('l16', 'L16'),
        ('taxi', 'Taxi'),
        ('fifteen_out', '15 Out'),
        ('land', 'Land'),
        ('notes', 'Remarks'),
        ('completed', 'Completed'),
    ),
    WorkingFlightScheduleCell.SIMULATORS: (
        ('event', 'Event'),
        ('device', 'Device/Code'),
        ('brief', 'BRF'),
        ('etd_eta', 'ETD/ETA'),
        ('crew', 'Crew'),
        ('tr', 'T&R'),
        ('tmr', 'TMR'),
        ('mission', 'MSN'),
        ('notes', 'Notes'),
    ),
    WorkingFlightScheduleCell.MEETINGS: (
        ('time', 'Time'),
        ('description', 'Description'),
        ('location', 'Location'),
        ('personnel', 'Personnel'),
        ('poc', 'POC'),
        ('notes', 'Notes'),
    ),
}
WORKING_SCHEDULE_SECTION_ORDER = (
    (WorkingFlightScheduleCell.FLIGHTS, 'Flights'),
)
WORKING_FLIGHT_TIME_FIELDS = {'taxi', 'fifteen_out', 'land'}
WORKING_FOOTER_CONDITIONS = (
    ('wt', 'WT'), ('rwy', 'RWY'), ('pa', 'PA'), ('temp', 'Temp'),
    ('pwr', 'PWR'), ('cg', 'CG'), ('fld_el', 'FLD EL'), ('alt', 'ALT'),
)
WORKING_FOOTER_PERFORMANCE = (
    ('roll', 'ROLL'), ('abort_w', 'Abort (W)'), ('abort_d', 'Abort (D)'),
    ('vchk_vrot_vlo', 'VCHK / VROT / VLO'), ('vl_fe', 'VL FE'), ('hwtr', 'HWTR'),
    ('g', 'G'), ('a', 'A'), ('trundle_sto', 'Trundle STO'), ('ssto_bsto', 'SSTO/BSTO'),
)
WORKING_FOOTER_NOTES = (
    ('flight_notes', 'Flight Notes'),
)
WORKING_FOOTER_AIRCRAFT = (('ac', 'A/C'), ('rit', 'RIT'), ('ru', 'RU'), ('sdl', 'SDL'), ('lrip', 'LRIP'))
MAINTENANCE_PERFORMANCE_FIELDS = ('rit', 'ru', 'sdl', 'lrip')
WORKING_SCHEDULE_COLUMNS[WorkingFlightScheduleCell.PERFORMANCE] = (
    *WORKING_FOOTER_CONDITIONS, *WORKING_FOOTER_PERFORMANCE, *WORKING_FOOTER_NOTES, *WORKING_FOOTER_AIRCRAFT,
)

S_SHOP_NAMES = ('S-1', 'S-2', 'S-4', 'S-5', 'S-6')
S_SHOP_LANE_KEYS = {
    'S-1': ScheduleAssignment.ROSTER,
    **S_SHOP_DASHBOARD_LANES,
}
S_SHOP_ICONS = {
    'S-1': 'fas fa-users',
    'S-2': 'fas fa-shield-alt',
    'S-4': 'fas fa-truck',
    'S-5': 'fas fa-bullhorn',
    'S-6': 'fas fa-network-wired',
}

ROSTER_SECTIONS = {
    'notes',
    'pilots',
    'airports',
    'airspace',
    'airspace_options',
    'simulators',
    'duties',
    'snivs',
    'mx',
    's2',
    's4',
    's5',
    's6',
    'codes',
}

SECTION_CODE_TYPES = {
    'notes': ScheduleCode.NOTE,
    'simulators': ScheduleCode.SIMULATOR,
    'duties': ScheduleCode.DUTY,
    'snivs': ScheduleCode.SNIV,
    'mx': ScheduleCode.MX,
    **S_SHOP_SECTION_CODE_TYPES,
    'codes': ScheduleCode.EVENT,
}
DUTY_SNIV_CODE_TYPES = (ScheduleCode.DUTY, ScheduleCode.SNIV)

AIRPORT_SUN_DATA = {
    'RJOI': {'name': 'Iwakuni', 'lat': 34.1439, 'lon': 132.2356},
    'RJFN': {'name': 'Nyutabaru', 'lat': 32.0836, 'lon': 131.4514},
    'RJFZ': {'name': 'Tsuiki', 'lat': 33.6850, 'lon': 131.0400},
}
MEETING_OVERRIDE_PREFIX = 'recurring_meeting_override:'
BRIEF_DURATION_MINUTES = 60
DEBRIEF_DURATION_MINUTES = 30
AIRSPACE_STATUS_COLORS = {
    ScheduleAssignment.AIRSPACE_UNRESERVED: '#6c757d',
    ScheduleAssignment.AIRSPACE_RESERVED: '#f0c04c',
    ScheduleAssignment.AIRSPACE_APPROVED: '#16c05b',
}
EXTERNAL_STATUS_DEFINITIONS = (
    ('Not Requested', '#6c757d'),
    ('Requested', '#f0c04c'),
    ('Approved', '#16c05b'),
    ('Denied', '#dc3545'),
)
UNASSIGNED_FLIGHT_COLOR = '#6c757d'
CREW_DAY_LANES = (ScheduleAssignment.FLIGHTS, ScheduleAssignment.SIMULATOR)
HOURLY_FORECAST_CACHE = {}
HOURLY_FORECAST_CACHE_SECONDS = 15 * 60
SCHEDULE_AIRPORT_COORDINATE_CACHE = {}


def normalize_s_shop_name(value):
    return 'S-1'


def s_shop_slug(shop_name):
    return str(shop_name or '').strip().lower().replace('-', '')


def get_s_shop_url(shop_name):
    return reverse('events:rosters')


def get_s_shop_archive_url(shop_name):
    return reverse('events:roster-archive')


def is_s_shop_lane(lane):
    return lane == ScheduleAssignment.ROSTER or str(lane or '').startswith('roster_s_')


def get_s_shop_name_for_code_type(code_type):
    return S_SHOP_CODE_LABELS.get(code_type, '')


def get_s_shop_lane_for_code_type(code_type):
    shop_name = get_s_shop_name_for_code_type(code_type)
    return S_SHOP_DASHBOARD_LANES.get(shop_name, '')


def get_s_shop_section_for_code_type(code_type):
    return S_SHOP_SECTIONS.get(code_type, '')


def get_s_shop_code_label(code_type):
    shop_name = get_s_shop_name_for_code_type(code_type)
    return f'{shop_name} Node' if shop_name else 'S-shop Node'


def is_code_roster_section(section):
    return section in SECTION_CODE_TYPES


def get_code_section_label(section, code_type=None):
    if section == 'notes':
        return 'Notes'
    if section == 'simulators':
        return 'Simulator Nodes'
    if section == 'duties':
        return 'Duties and SNIVs'
    if section == 'snivs':
        return 'SNIV Types'
    if section == 'mx':
        return 'MX Nodes'
    if code_type in S_SHOP_CODE_TYPE_VALUES:
        return f'{get_s_shop_name_for_code_type(code_type)} Nodes'
    return 'Codes'


def get_code_section_item_label(section, code_type=None):
    if section == 'notes':
        return 'Note'
    if section == 'simulators':
        return 'Simulator Node'
    if section == 'duties':
        return 'Duty/SNIV'
    if section == 'snivs':
        return 'SNIV'
    if section == 'mx':
        return 'MX Node'
    if code_type in S_SHOP_CODE_TYPE_VALUES:
        return f'{get_s_shop_name_for_code_type(code_type)} Node'
    return 'Code'


def code_section_uses_title(section, code_type=None):
    return section in ('duties', 'snivs', 'mx', 'notes') or code_type in S_SHOP_CODE_TYPE_VALUES


def get_code_form_kwargs(section):
    if section == 'duties':
        return {'fixed_code_type': None, 'allowed_code_types': DUTY_SNIV_CODE_TYPES}
    return {'fixed_code_type': SECTION_CODE_TYPES.get(section)}


def build_s_shop_node_menus():
    roster_events_by_shop = {'S-1': []}
    roster_events = (
        RosterEvent.objects
        .filter(is_active=True)
        .order_by('start_time', 'title')
    )

    for roster_event in roster_events:
        member_count = roster_event.members.count()
        roster_events_by_shop['S-1'].append({
            'node_type': 'roster_event',
            'id': roster_event.id,
            'title': roster_event.title,
            'subtitle': f'{member_count} member{"s" if member_count != 1 else ""}',
            'color': roster_event.color,
            'code_type': 'roster',
            'agency_shop': '',
            'edit_url': get_s_shop_url('S-1') + f'?event={roster_event.id}',
        })

    shop_nodes = [
        {
            'name': shop_name,
            'slug': s_shop_slug(shop_name),
            'icon': S_SHOP_ICONS.get(shop_name, 'fas fa-clipboard-list'),
            'editor_url': get_s_shop_url(shop_name),
            'archive_url': get_s_shop_archive_url(shop_name),
            'lane': S_SHOP_LANE_KEYS[shop_name],
            'nodes': roster_events_by_shop.get(shop_name, []),
            'is_roster': shop_name == 'S-1',
            'is_code_shop': False,
        }
        for shop_name in ('S-1',)
    ]
    for shop_name in ('S-2', 'S-4', 'S-5', 'S-6'):
        code_type = S_SHOP_CODE_TYPES[shop_name]
        section = get_s_shop_section_for_code_type(code_type)
        nodes = [
            {
                'node_type': 'code',
                'id': code.id,
                'title': code.label,
                'subtitle': code.notes,
                'color': code.color,
                'code_type': code.code_type,
                'agency_shop': '',
                'edit_url': f'{reverse("events:roster")}?section={section}&code={code.id}#code-roster-form',
            }
            for code in ScheduleCode.objects.filter(code_type=code_type, is_active=True).order_by('order', 'label', 'code')
        ]
        sections = []
        if shop_name == 'S-4':
            s4_agencies = [
                {
                    'node_type': 'external_agency',
                    'id': agency.id,
                    'title': agency.name,
                    'subtitle': 'S-4 Agency',
                    'color': '#f0c04c',
                    'code_type': '',
                    'agency_shop': agency.shop,
                    'edit_url': f'{reverse("events:external-agencies")}?section=agencies&shop=s4&agency={agency.id}#external-agency-form',
                }
                for agency in get_external_agencies_for_shop(ExternalAgency.SHOP_S4).order_by('order', 'name')
            ]
            sections = [
                {
                    'title': 'External Agencies',
                    'icon': 'fas fa-handshake',
                    'editor_url': f'{reverse("events:external-agencies")}?section=agencies&shop=s4#external-agency-form',
                    'empty_text': 'No S-4 external agencies yet.',
                    'lane': S4_DASHBOARD_LANE,
                    'nodes': s4_agencies,
                },
                {
                    'title': 'S-4',
                    'icon': S_SHOP_ICONS.get(shop_name, 'fas fa-truck'),
                    'editor_url': f'{reverse("events:roster")}?section={section}#code-roster-form',
                    'empty_text': 'No S-4 nodes yet.',
                    'lane': S4_DASHBOARD_LANE,
                    'nodes': nodes,
                },
            ]
        shop_nodes.append({
            'name': shop_name,
            'slug': s_shop_slug(shop_name),
            'icon': S_SHOP_ICONS.get(shop_name, 'fas fa-clipboard-list'),
            'editor_url': f'{reverse("events:roster")}?section={section}#code-roster-form',
            'extra_editor_url': '',
            'archive_url': '',
            'section': section,
            'code_type': code_type,
            'lane': S_SHOP_DASHBOARD_LANES[shop_name],
            'nodes': nodes,
            'sections': sections,
            'is_roster': False,
            'is_code_shop': True,
        })
    return shop_nodes


def archive_finished_events():
    now = timezone.now()
    Event.objects.filter(
        is_archived=False
    ).filter(
        Q(end_time__isnull=False, end_time__lte=now)
        | Q(end_time__isnull=True, start_time__lte=now)
    ).update(is_archived=True, archived_at=now)


def ensure_external_agency_statuses():
    statuses = []
    for order, (label, color) in enumerate(EXTERNAL_STATUS_DEFINITIONS):
        status = ExternalAgencyStatus.objects.filter(label__iexact=label).first()
        if status:
            update_fields = []
            if status.label != label:
                status.label = label
                update_fields.append('label')
            if status.color != color:
                status.color = color
                update_fields.append('color')
            if not status.is_active:
                status.is_active = True
                update_fields.append('is_active')
            if status.order != order:
                status.order = order
                update_fields.append('order')
            if update_fields:
                status.save(update_fields=update_fields)
        else:
            status = ExternalAgencyStatus.objects.create(
                label=label,
                color=color,
                is_active=True,
                order=order,
            )
        statuses.append(status)
    return statuses


def get_external_agency_statuses():
    return ensure_external_agency_statuses()


def get_default_external_agency_status():
    statuses = ensure_external_agency_statuses()
    return statuses[0] if statuses else None


def get_external_agencies_for_shop(shop):
    return ExternalAgency.objects.filter(is_active=True, shop=shop)


def get_external_agency_schedule_lane(agency):
    if agency and getattr(agency, 'shop', ExternalAgency.SHOP_S3) == ExternalAgency.SHOP_S4:
        return S4_DASHBOARD_LANE
    return ScheduleAssignment.FLIGHTS


def get_external_agency_lane_error(agency):
    if agency and getattr(agency, 'shop', ExternalAgency.SHOP_S3) == ExternalAgency.SHOP_S4:
        return 'S-4 external agency nodes can only go in the S-4 dashboard dropdown.'
    return 'S-3 external agency nodes can only go in Flights.'


def get_s_shop_lane_error_for_code_type(code_type):
    shop_name = get_s_shop_name_for_code_type(code_type)
    return f'{shop_name} nodes can only go in the {shop_name} dashboard dropdown.' if shop_name else 'S-shop nodes can only go in their matching dashboard dropdown.'


def can_drop_assignment_in_s_shop_lane(assignment, lane):
    if is_roster_event_assignment(assignment):
        return lane == ScheduleAssignment.ROSTER
    if assignment.code and assignment.code.code_type in S_SHOP_CODE_TYPE_VALUES:
        return lane == get_s_shop_lane_for_code_type(assignment.code.code_type)
    if assignment.external_agency_id:
        return get_external_agency_schedule_lane(assignment.external_agency) == S4_DASHBOARD_LANE
    return False


class EventListView(LoginRequiredMixin, View):
    def get(self, request, *args, **kwargs):
        archive_finished_events()
        selected_date = get_selected_week_date(request)
        week_context = build_week_schedule(selected_date, request.user)

        return render(request, 'events/event_list.html', {
            'is_archive': False,
            **week_context,
        })


class WeeklyScheduleSummaryView(LoginRequiredMixin, View):
    def get(self, request, *args, **kwargs):
        selected_date = get_selected_week_date(request)
        week_start = selected_date - timedelta(days=selected_date.weekday())
        week_end = week_start + timedelta(days=6)
        assignments = get_assignments_for_week(week_start, week_end)
        pilots = list(Pilot.objects.filter(is_active=True))
        actual_flight_summary = build_actual_flight_summary(week_start, week_end, assignments)

        return render(request, 'events/weekly_summary.html', {
            'week_start': week_start,
            'week_end': week_end,
            'previous_week': (week_start - timedelta(days=7)).isoformat(),
            'next_week': (week_start + timedelta(days=7)).isoformat(),
            'current_week': week_start.isoformat(),
            'back_to_schedule_url': f'{reverse("events:home")}?week={timezone.localdate().isoformat()}',
            'week_label': f'{week_start.strftime("%d %b")} - {week_end.strftime("%d %b %Y")}',
            'pilot_summaries': build_weekly_pilot_summaries(pilots, assignments, actual_flight_summary['pilots']),
            'weekly_summary': build_weekly_schedule_summary(assignments, actual_flight_summary),
        })


class WorkingFlightScheduleView(LoginRequiredMixin, View):
    def get(self, request, *args, **kwargs):
        selected_date = get_selected_week_date(request)
        return render(request, 'events/working_flight_schedule.html', build_working_flight_schedule_context(selected_date, request.user))


MAINTENANCE_PARKING_LINES = (
    {'slug': 'eight', 'name': '8 Line', 'spots': ('5', '4', '3', '2', '1')},
    {'slug': 'seven', 'name': '7 Line', 'spots': ('5', '4', '3', '2', '1')},
    {'slug': 'six', 'name': '6 Line', 'spots': ('5', '4', '3', '2', '1')},
    {'slug': 'five', 'name': '5 Line', 'spots': ('5', '4', '3', '2', '1')},
)

MAINTENANCE_PARKING_AREAS = (
    {'key': 'area:off-station', 'slug': 'off-station', 'name': 'Off Station'},
    {'key': 'hangar:6030n', 'slug': '6030n', 'name': '6030N'},
    {'key': 'hangar:242', 'slug': '242-hangar', 'name': '242 Hangar'},
    {'key': 'hangar:121', 'slug': '121-hangar', 'name': '121 Hangar'},
    {'key': 'hangar:mod', 'slug': 'mod-hangar', 'name': 'MOD Hangar'},
)

MAINTENANCE_STATE_CATEGORY_ORDER = (
    MaintenanceAircraft.GOOD,
    MaintenanceAircraft.STANDBY,
    MaintenanceAircraft.STALE,
    MaintenanceAircraft.DOWN,
)

MAINTENANCE_STATE_COLORS = {
    MaintenanceAircraft.GOOD: '#18f25a',
    MaintenanceAircraft.STANDBY: '#57dfff',
    MaintenanceAircraft.STALE: '#6f7478',
    MaintenanceAircraft.DOWN: '#ff1010',
}

MAINTENANCE_READINESS_NODES = (
    {
        'key': 'pmc',
        'title': 'PMC',
        'notes': 'Projected aircraft becomes PMC.',
        'default_duration_minutes': SLOT_MINUTES,
        'color': MAINTENANCE_STATE_COLORS[MaintenanceAircraft.GOOD],
    },
    {
        'key': 'fmc',
        'title': 'FMC',
        'notes': 'Projected aircraft becomes FMC.',
        'default_duration_minutes': SLOT_MINUTES,
        'color': MAINTENANCE_STATE_COLORS[MaintenanceAircraft.STANDBY],
    },
    {
        'key': 'down',
        'title': 'DOWN',
        'notes': 'Projected aircraft goes down.',
        'default_duration_minutes': SLOT_MINUTES,
        'color': MAINTENANCE_STATE_COLORS[MaintenanceAircraft.DOWN],
    },
)

MAINTENANCE_STATUS_ROLLOVER_TIME = time(17, 0)

MAINTENANCE_AIRCRAFT_SEED = (
    {'bf': 'BF-87', 'buno': '169623', 'side_number': '242', 'state': MaintenanceAircraft.GOOD, 'last_flown': '25-Aug-26', 'days_label': '6 Days', 'preservation': 'DAS 1', 'notes': '', 'loadout': 'LRIP 11', 'location_key': 'spot:five:1'},
    {'bf': 'BF-73', 'buno': '169609', 'side_number': '21', 'state': MaintenanceAircraft.DOWN, 'last_flown': '31-Jan-25', 'days_label': '577 Days', 'preservation': 'Level 3', 'notes': 'Long Term Down\nEnd caps\nCanopy build-up\nLF INST', 'loadout': '', 'location_key': 'hangar:242'},
    {'bf': 'BF-82', 'buno': '169618', 'side_number': '22', 'state': MaintenanceAircraft.DOWN, 'last_flown': '17-Jul-26', 'days_label': '45 Days', 'preservation': 'DAS', 'notes': 'EW\nIPP Fail (PTMSC)', 'loadout': '', 'location_key': 'spot:five:4'},
    {'bf': 'BF-95', 'buno': '169680', 'side_number': '23', 'state': MaintenanceAircraft.GOOD, 'last_flown': '12-Aug-26', 'days_label': '19 Days', 'preservation': 'UHF (NPC)', 'notes': 'Note', 'loadout': 'LRIP 12/13', 'location_key': 'spot:five:3'},
    {'bf': 'BF-96', 'buno': '169681', 'side_number': '25', 'state': MaintenanceAircraft.STALE, 'last_flown': '19-Apr-26', 'days_label': '134 Days', 'preservation': 'Level 2', 'notes': 'EW\nCC Pair\nSeals / Segments\nOVP TCTD\nKEK / TDL Update', 'loadout': '', 'location_key': 'hangar:6030n'},
    {'bf': 'BF-106', 'buno': '169691', 'side_number': '26', 'state': MaintenanceAircraft.STALE, 'last_flown': '22-Dec-25', 'days_label': '252 Days', 'preservation': 'Level 2', 'notes': 'CC Pair\n1109 RMV\nKEK / TOL Update\n3314 NP', 'loadout': 'LRIP 12/13', 'location_key': 'spot:five:5', 'is_highlighted': True},
    {'bf': 'BF-107', 'buno': '169692', 'side_number': '27', 'state': MaintenanceAircraft.GOOD, 'last_flown': '25-Aug-26', 'days_label': '6 Days', 'preservation': 'Level 2', 'notes': 'Hazy canopy\nCC Pair', 'loadout': '', 'location_key': MaintenanceAircraft.LOCATION_POOL},
    {'bf': 'BF-110', 'buno': '169695', 'side_number': '28', 'state': MaintenanceAircraft.DOWN, 'last_flown': '5-Aug-26', 'days_label': '26 Days', 'preservation': 'Level 2', 'notes': 'Station PPS\nTF DAS\nLift fan install\nEU\nTL 1', 'loadout': '', 'location_key': 'hangar:242'},
    {'bf': 'BF-114', 'buno': '169787', 'side_number': '29', 'state': MaintenanceAircraft.DOWN, 'last_flown': '16-Aug-26', 'days_label': '15 Days', 'preservation': 'Level 1', 'notes': 'Upper AME fuel leak', 'loadout': '', 'location_key': 'hangar:242', 'is_highlighted': True},
    {'bf': 'BF-123', 'buno': '169916', 'side_number': '30', 'state': MaintenanceAircraft.DOWN, 'last_flown': '14-Aug-26', 'days_label': '17 Days', 'preservation': 'Level 1', 'notes': 'PS keys\nTA DAS\nXC\nMLG tire\nESGV oil', 'loadout': '', 'location_key': 'area:off-station'},
    {'bf': 'BF-124', 'buno': '169917', 'side_number': '31', 'state': MaintenanceAircraft.DOWN, 'last_flown': '27-Jul-26', 'days_label': '35 Days', 'preservation': 'Level 1', 'notes': 'TA DAS\nLightning Strike', 'loadout': '', 'location_key': 'hangar:242'},
    {'bf': 'BF-125', 'buno': '169918', 'side_number': '32', 'state': MaintenanceAircraft.STANDBY, 'last_flown': '3-Jul-26', 'days_label': '59 Days', 'preservation': 'Level 2', 'notes': 'EW\nRadar\nCC Pair', 'loadout': '', 'location_key': 'hangar:6030n'},
    {'bf': 'BF-80', 'buno': '169616', 'side_number': '80', 'state': MaintenanceAircraft.DOWN, 'last_flown': '16-Aug-26', 'days_label': '15 Days', 'preservation': 'Level 2', 'notes': 'EW\nTFR\nDAS\nNacelle Fan', 'loadout': '', 'location_key': MaintenanceAircraft.LOCATION_POOL},
    {'bf': 'BF-83', 'buno': '169619', 'side_number': '83', 'state': MaintenanceAircraft.GOOD, 'last_flown': '17-Jul-26', 'days_label': '45 Days', 'preservation': 'Level 2', 'notes': 'EW\nB2 RWR\nINTG', 'loadout': 'LRIP 12/13', 'location_key': 'spot:six:2'},
    {'bf': 'BF-112', 'buno': '169697', 'side_number': '112', 'state': MaintenanceAircraft.GOOD, 'last_flown': '10-Aug-26', 'days_label': '21 Days', 'preservation': 'Level 2', 'notes': 'EW\nLS DAS\nINTG', 'loadout': 'LRIP 12/13', 'location_key': 'spot:five:2'},
    {'bf': 'BF-117', 'buno': '169796', 'side_number': '117', 'state': MaintenanceAircraft.GOOD, 'last_flown': '25-Aug-26', 'days_label': '6 Days', 'preservation': 'Level 1', 'notes': '', 'loadout': 'LRIP 12/13', 'location_key': 'spot:seven:1'},
    {'bf': '', 'buno': '', 'side_number': '5', 'state': MaintenanceAircraft.GOOD, 'last_flown': '', 'days_label': '', 'preservation': '', 'notes': '', 'loadout': 'LRIP 12/13', 'location_key': 'spot:six:5'},
)


def get_maintenance_spot_key(line_slug, spot_number):
    return f'spot:{line_slug}:{spot_number}'


def get_maintenance_parking_areas():
    areas = [dict(area) for area in MAINTENANCE_PARKING_AREAS]
    if current_unit().slug != 'vmfa-242':
        for area in areas:
            if area['key'] == 'hangar:242':
                area['name'] = f'{current_unit().name} Hangar'
    return areas


def get_maintenance_location_map():
    locations = {
        MaintenanceAircraft.LOCATION_POOL: {
            'label': 'Status Board Pool',
            'single': False,
        },
    }
    for area in get_maintenance_parking_areas():
        locations[area['key']] = {
            'label': area['name'],
            'single': False,
        }
    for line in MAINTENANCE_PARKING_LINES:
        for spot_number in line['spots']:
            locations[get_maintenance_spot_key(line['slug'], spot_number)] = {
                'label': f'{line["name"]} Spot {spot_number}',
                'single': True,
            }
    return locations


def ensure_maintenance_aircraft_seeded():
    if current_unit().slug != 'vmfa-242' or MaintenanceAircraft.objects.exists():
        return

    for order, aircraft_data in enumerate(MAINTENANCE_AIRCRAFT_SEED, start=1):
        defaults = {
            **aircraft_data,
            'order': order,
            'is_highlighted': aircraft_data.get('is_highlighted', False),
        }
        aircraft, created = MaintenanceAircraft.objects.get_or_create(
            side_number=aircraft_data['side_number'],
            defaults=defaults,
        )
        if created:
            continue

        update_fields = []
        for field_name in ('bf', 'buno', 'state', 'last_flown', 'days_label', 'preservation', 'loadout', 'notes'):
            if not getattr(aircraft, field_name) and aircraft_data.get(field_name):
                setattr(aircraft, field_name, aircraft_data[field_name])
                update_fields.append(field_name)
        if aircraft.order != order:
            aircraft.order = order
            update_fields.append('order')
        if aircraft_data.get('is_highlighted') and not aircraft.is_highlighted:
            aircraft.is_highlighted = True
            update_fields.append('is_highlighted')
        if update_fields:
            aircraft.save(update_fields=[*update_fields, 'updated_at'])


def build_maintenance_daily_status_defaults(aircraft, source_status=None, board_date=None, copied_from_date=None):
    source = source_status or aircraft
    return {
        'side_number': getattr(source, 'side_number', aircraft.side_number),
        'bf': getattr(source, 'bf', aircraft.bf),
        'buno': getattr(source, 'buno', aircraft.buno),
        'state': getattr(source, 'state', aircraft.state),
        'last_flown': getattr(source, 'last_flown', aircraft.last_flown),
        'days_label': getattr(source, 'days_label', aircraft.days_label),
        'preservation': getattr(source, 'preservation', aircraft.preservation),
        'loadout': getattr(source, 'loadout', aircraft.loadout),
        **{field: getattr(source, field, getattr(aircraft, field)) for field in MAINTENANCE_PERFORMANCE_FIELDS},
        'notes': getattr(source, 'notes', aircraft.notes),
        'location_key': getattr(source, 'location_key', aircraft.location_key),
        'is_highlighted': getattr(source, 'is_highlighted', aircraft.is_highlighted),
        'order': getattr(source, 'order', aircraft.order),
        'copied_from_date': copied_from_date,
    }


def get_maintenance_daily_status_source(aircraft, board_date, source_date=None):
    source_statuses = MaintenanceAircraftDailyStatus.objects.filter(aircraft=aircraft)
    if source_date:
        return source_statuses.filter(board_date=source_date).first()
    return source_statuses.filter(board_date__lt=board_date).order_by('-board_date').first()


def ensure_maintenance_status_board_for_date(board_date, source_date=None):
    board_date = board_date or timezone.localdate()
    if board_date < timezone.localdate():
        return list(
            MaintenanceAircraftDailyStatus.objects
            .select_related('aircraft')
            .filter(board_date=board_date)
            .order_by('order', 'side_number')
        )

    ensure_maintenance_aircraft_seeded()
    active_aircraft = list(MaintenanceAircraft.objects.filter(is_active=True))
    existing_aircraft_ids = set(
        MaintenanceAircraftDailyStatus.objects
        .filter(board_date=board_date, aircraft__isnull=False)
        .values_list('aircraft_id', flat=True)
    )

    for aircraft in active_aircraft:
        if aircraft.pk in existing_aircraft_ids:
            continue
        source_status = get_maintenance_daily_status_source(aircraft, board_date, source_date)
        MaintenanceAircraftDailyStatus.objects.create(
            aircraft=aircraft,
            board_date=board_date,
            **build_maintenance_daily_status_defaults(
                aircraft,
                source_status=source_status,
                board_date=board_date,
                copied_from_date=source_status.board_date if source_status else source_date,
            ),
        )

    return list(
        MaintenanceAircraftDailyStatus.objects
        .select_related('aircraft')
        .filter(board_date=board_date)
        .order_by('order', 'side_number')
    )


def rollover_maintenance_status_board_if_due(local_now=None):
    local_now = timezone.localtime(local_now or timezone.now())
    if local_now.time() < MAINTENANCE_STATUS_ROLLOVER_TIME:
        return []

    source_date = local_now.date()
    target_date = source_date + timedelta(days=1)
    ensure_maintenance_status_board_for_date(source_date)
    return ensure_maintenance_status_board_for_date(target_date, source_date=source_date)


def parse_maintenance_last_flown(value):
    raw_value = re.sub(r'\s+', ' ', (value or '').strip())
    if not raw_value:
        return None
    for date_format in ('%Y-%m-%d', '%d-%b-%y', '%d-%b-%Y', '%d %b %y', '%d %b %Y', '%m/%d/%Y', '%m/%d/%y'):
        try:
            return datetime.strptime(raw_value, date_format).date()
        except ValueError:
            continue
    return None


def format_maintenance_last_flown(value):
    last_flown_date = parse_maintenance_last_flown(value)
    if not last_flown_date:
        return (value or '').strip()
    return last_flown_date.strftime('%d-%b-%y')


def get_maintenance_days_since_last_flown(value, as_of_date=None):
    last_flown_date = parse_maintenance_last_flown(value)
    if not last_flown_date:
        return ''
    day_count = max(0, ((as_of_date or timezone.localdate()) - last_flown_date).days)
    return f'{day_count} Day' if day_count == 1 else f'{day_count} Days'


def serialize_maintenance_aircraft(aircraft, location_map=None):
    location_map = location_map or get_maintenance_location_map()
    location_key = aircraft.location_key if aircraft.location_key in location_map else MaintenanceAircraft.LOCATION_POOL
    last_flown = format_maintenance_last_flown(aircraft.last_flown)
    is_daily_status = hasattr(aircraft, 'board_date')
    aircraft_id = aircraft.aircraft_id if is_daily_status else aircraft.id
    board_date = aircraft.board_date if is_daily_status else None
    return {
        'id': aircraft_id or '',
        'aircraft_id': aircraft_id or '',
        'status_id': aircraft.id if is_daily_status else '',
        'board_date': board_date.isoformat() if board_date else '',
        'bf': aircraft.bf,
        'buno': aircraft.buno,
        'side': aircraft.side_number,
        'state': aircraft.state,
        'state_label': dict(MaintenanceAircraft.STATE_CHOICES).get(aircraft.state, aircraft.state),
        'state_color': MAINTENANCE_STATE_COLORS.get(aircraft.state, '#6f7478'),
        'last_flown': last_flown,
        'days': get_maintenance_days_since_last_flown(last_flown, board_date),
        'preservation': aircraft.preservation,
        'loadout': aircraft.loadout,
        **{field: getattr(aircraft, field) for field in MAINTENANCE_PERFORMANCE_FIELDS},
        'raw_notes': aircraft.notes,
        'notes': aircraft.notes_list,
        'highlight': aircraft.is_highlighted,
        'location_key': location_key,
        'location_label': location_map.get(location_key, {}).get('label', 'Status Board Pool'),
    }


def get_maintenance_aircraft_by_location(serialized_aircraft, location_map):
    by_location = {location_key: [] for location_key in location_map}
    for item in serialized_aircraft:
        location_key = item.get('location_key') if item.get('location_key') in location_map else MaintenanceAircraft.LOCATION_POOL
        by_location.setdefault(location_key, []).append(item)
    return by_location


def build_maintenance_aircraft_categories(serialized_aircraft):
    labels = dict(MaintenanceAircraft.STATE_CHOICES)
    categories = []
    for state in MAINTENANCE_STATE_CATEGORY_ORDER:
        categories.append({
            'key': state,
            'label': labels.get(state, state),
            'color': MAINTENANCE_STATE_COLORS.get(state, '#d9d9d9'),
            'aircraft': [item for item in serialized_aircraft if item['state'] == state],
        })
    return categories


def get_maintenance_aircraft_tally(board_date=None, serialized_aircraft=None):
    rollover_maintenance_status_board_if_due()
    if serialized_aircraft is None:
        statuses = ensure_maintenance_status_board_for_date(board_date or timezone.localdate())
        states = [status.state for status in statuses if status.aircraft_id]
    else:
        states = [aircraft.get('state') for aircraft in serialized_aircraft if aircraft.get('aircraft_id')]

    return build_maintenance_aircraft_tally_from_states(states)


def build_maintenance_aircraft_tally_from_states(states):
    states = [state for state in states if state]

    counts = {state: 0 for state, _label in MaintenanceAircraft.STATE_CHOICES}
    for state in states:
        counts[state] = counts.get(state, 0) + 1

    pmc_count = counts.get(MaintenanceAircraft.GOOD, 0)
    fmc_count = counts.get(MaintenanceAircraft.STANDBY, 0)
    return {
        'pmc': pmc_count,
        'fmc': fmc_count,
        'flyable': pmc_count + fmc_count,
        'down': counts.get(MaintenanceAircraft.DOWN, 0),
        'stale': counts.get(MaintenanceAircraft.STALE, 0),
        'total': len(states),
    }


def get_maintenance_readiness_state(node):
    title = (node.title or node.display_title or '').strip().upper()
    if title == 'PMC':
        return MaintenanceAircraft.GOOD
    if title == 'FMC':
        return MaintenanceAircraft.STANDBY
    if title == 'DOWN':
        return MaintenanceAircraft.DOWN
    return ''


def get_maintenance_readiness_nodes_for_date(selected_date):
    return [
        node
        for node in (
            MaintenancePlanNode.objects
            .select_related('aircraft')
            .filter(plan_date=selected_date, template__isnull=True, code__isnull=True)
            .order_by('start_time', 'aircraft__order', 'aircraft__side_number', 'id')
        )
        if is_maintenance_readiness_node(node) and get_maintenance_readiness_state(node)
    ]


def get_projected_maintenance_aircraft_tally(selected_date, readiness_nodes=None):
    daily_statuses = ensure_maintenance_status_board_for_date(selected_date)
    states_by_aircraft_id = {
        status.aircraft_id: status.state
        for status in daily_statuses
        if status.aircraft_id
    }

    nodes = readiness_nodes if readiness_nodes is not None else get_maintenance_readiness_nodes_for_date(selected_date)
    for node in sorted(nodes, key=lambda item: (item.start_time, item.id)):
        if not node.aircraft_id:
            continue
        readiness_state = get_maintenance_readiness_state(node)
        if readiness_state:
            states_by_aircraft_id[node.aircraft_id] = readiness_state

    return build_maintenance_aircraft_tally_from_states(states_by_aircraft_id.values())


def build_note_assignment_notes(visible_notes=''):
    visible_notes = (visible_notes or '').strip()
    return '\n'.join(part for part in (NOTE_NODE_MARKER, visible_notes) if part)


def get_note_assignment_text(notes):
    if not notes:
        return ''
    lines = notes.splitlines()
    if lines and lines[0].strip() == NOTE_NODE_MARKER:
        return '\n'.join(lines[1:]).strip()
    return notes.strip()


def is_note_assignment(assignment):
    notes = assignment.notes or ''
    first_line = notes.splitlines()[0].strip() if notes.splitlines() else ''
    return (
        first_line == NOTE_NODE_MARKER
        or (
            (assignment.title or '').strip().lower() == NOTE_NODE_TITLE.lower()
            and not assignment.pilot_id
            and not assignment.secondary_pilot_id
            and not assignment.code_id
            and not assignment.external_agency_id
        )
    )


def get_maintenance_page_context(request, selected_date, view_mode='schedule'):
    context = build_maintenance_control_context(selected_date, request.user)
    aircraft_add_route = 'events:maintenance-status-board' if view_mode == 'status' else 'events:maintenance-control'
    week_start = selected_date - timedelta(days=selected_date.weekday())
    status_board_can_edit = can_edit_maintenance_status_board(request.user, selected_date)
    status_board_is_past = selected_date < timezone.localdate()
    context.update({
        'maintenance_view_mode': view_mode,
        'status_board_is_past': status_board_is_past,
        'status_board_read_only_message': 'Old status boards are read-only.' if status_board_is_past else '',
        'selected_date': selected_date,
        'selected_date_iso': selected_date.isoformat(),
        'maintenance_week_days': build_maintenance_week_days(selected_date),
        'maintenance_previous_week': (week_start - timedelta(days=7)).isoformat(),
        'maintenance_next_week': (week_start + timedelta(days=7)).isoformat(),
        'maintenance_previous_date': (selected_date - timedelta(days=1)).isoformat(),
        'maintenance_next_date': (selected_date + timedelta(days=1)).isoformat(),
        'selected_day_label': selected_date.strftime('%A, %b %d, %Y'),
        'back_to_schedule_url': f'{reverse("events:home")}?week={selected_date.isoformat()}',
        'maintenance_aircraft_add_url': f'{reverse(aircraft_add_route)}?week={selected_date.isoformat()}',
        'maintenance_aircraft_move_url': reverse('events:maintenance-aircraft-move'),
        'maintenance_month_url': f'{reverse("events:maintenance-month")}?month={selected_date.strftime("%Y-%m")}',
        'maintenance_control_url': f'{reverse("events:maintenance-control")}?week={selected_date.isoformat()}',
        'maintenance_parking_url': f'{reverse("events:maintenance-parking-plan")}?week={selected_date.isoformat()}',
        'maintenance_status_url': f'{reverse("events:maintenance-status-board")}?week={selected_date.isoformat()}',
        'maintenance_aircraft_update_url': reverse('events:maintenance-aircraft-update'),
        'maintenance_aircraft_reorder_url': reverse('events:maintenance-aircraft-reorder'),
        'maintenance_plan_drop_url': reverse('events:maintenance-plan-drop'),
        'maintenance_plan_resize_url': reverse('events:maintenance-plan-resize'),
        'maintenance_plan_update_url': reverse('events:maintenance-plan-update'),
        'maintenance_plan_delete_url': reverse('events:maintenance-plan-delete'),
        'maintenance_mx_nodes_url': reverse('events:maintenance-plan-nodes'),
    })
    if view_mode == 'status':
        context['can_edit_maintenance'] = status_board_can_edit
    return context


def build_maintenance_week_days(selected_date):
    week_start = selected_date - timedelta(days=selected_date.weekday())
    days = []
    for offset in range(7):
        current_date = week_start + timedelta(days=offset)
        days.append({
            'date': current_date,
            'iso': current_date.isoformat(),
            'label': current_date.strftime('%a'),
            'short_date': current_date.strftime('%d %b'),
            'active': current_date == selected_date,
            'url': f'{reverse("events:maintenance-control")}?week={current_date.isoformat()}',
        })
    return days


def can_edit_maintenance_control(user):
    return can_manage_unit(user)


def can_edit_maintenance_status_board(user, selected_date):
    return can_edit_maintenance_control(user) and selected_date >= timezone.localdate()


def handle_maintenance_aircraft_add(request, selected_date, view_mode='schedule'):
    if not can_edit_maintenance_control(request.user):
        return JsonResponse({'error': 'Only admins can add aircraft to Maintenance Control.'}, status=403)
    if view_mode == 'status' and not can_edit_maintenance_status_board(request.user, selected_date):
        context = get_maintenance_page_context(request, selected_date, view_mode=view_mode)
        context.update({
            'maintenance_aircraft_form_errors': ['Old status boards are read-only.'],
            'maintenance_aircraft_form_data': request.POST,
        })
        return render(request, 'events/maintenance_control.html', context, status=403)

    side_number = (request.POST.get('side_number') or '').strip()[:12]
    state = (request.POST.get('state') or MaintenanceAircraft.GOOD).strip()
    valid_states = {value for value, _label in MaintenanceAircraft.STATE_CHOICES}
    form_errors = []
    if not side_number:
        form_errors.append('Side number is required.')
    if state not in valid_states:
        form_errors.append('Choose a valid aircraft category.')
    existing_aircraft = MaintenanceAircraft.objects.filter(side_number__iexact=side_number).first() if side_number else None
    if existing_aircraft and existing_aircraft.is_active:
        form_errors.append(f'Aircraft {side_number} is already on the board.')

    if form_errors:
        context = get_maintenance_page_context(request, selected_date, view_mode=view_mode)
        context.update({
            'maintenance_aircraft_form_errors': form_errors,
            'maintenance_aircraft_form_data': request.POST,
        })
        return render(request, 'events/maintenance_control.html', context, status=400)

    if existing_aircraft:
        aircraft = existing_aircraft
        aircraft.side_number = side_number
        aircraft.buno = (request.POST.get('buno') or '').strip()[:24]
        aircraft.state = state
        aircraft.notes = (request.POST.get('notes') or '').strip()
        aircraft.location_key = MaintenanceAircraft.LOCATION_POOL
        aircraft.order = MaintenanceAircraft.objects.filter(is_active=True).count() + 1
        aircraft.is_active = True
        aircraft.save(update_fields=[
            'side_number',
            'buno',
            'state',
            'notes',
            'location_key',
            'order',
            'is_active',
            'updated_at',
        ])
    else:
        aircraft = MaintenanceAircraft.objects.create(
            side_number=side_number,
            buno=(request.POST.get('buno') or '').strip()[:24],
            state=state,
            notes=(request.POST.get('notes') or '').strip(),
            location_key=MaintenanceAircraft.LOCATION_POOL,
            order=MaintenanceAircraft.objects.filter(is_active=True).count() + 1,
        )
    MaintenanceAircraftDailyStatus.objects.update_or_create(
        aircraft=aircraft,
        board_date=selected_date,
        defaults=build_maintenance_daily_status_defaults(aircraft),
    )
    redirect_route = 'events:maintenance-status-board' if view_mode == 'status' else 'events:maintenance-control'
    return redirect(f'{reverse(redirect_route)}?week={selected_date.isoformat()}#mx-aircraft-roster')


def get_maintenance_board_date_from_request(request):
    raw_date = (
        request.POST.get('board_date')
        or request.POST.get('plan_date')
        or request.POST.get('week')
        or request.GET.get('week')
        or ''
    )
    return parse_date(raw_date) or get_selected_week_date(request)


def parse_maintenance_time(raw_time):
    raw_time = (raw_time or '').strip()
    for pattern in ('%H:%M', '%H%M'):
        try:
            return datetime.strptime(raw_time, pattern).time()
        except ValueError:
            continue
    return None


def combine_maintenance_datetime(date_value, time_value):
    combined = datetime.combine(date_value, time_value)
    if time_value.hour < SCHEDULE_START_HOUR:
        combined += timedelta(days=1)
    return combined


def get_maintenance_node_end_time(selected_date, start_time, duration_minutes):
    start_dt = combine_maintenance_datetime(selected_date, start_time)
    schedule_end = datetime.combine(selected_date + timedelta(days=1), time(0, 0))
    end_dt = start_dt + timedelta(minutes=max(SLOT_MINUTES, duration_minutes))
    if end_dt > schedule_end:
        end_dt = schedule_end
    if end_dt <= start_dt:
        end_dt = start_dt + timedelta(minutes=SLOT_MINUTES)
    return end_dt.time()


def get_maintenance_template_duration(template):
    if not template:
        return 60
    if isinstance(template, dict):
        duration_minutes = template.get('default_duration_minutes', 60)
    else:
        duration_minutes = getattr(template, 'default_duration_minutes', 60)
    return max(SLOT_MINUTES, int(duration_minutes or 60))


def get_maintenance_readiness_templates():
    return [dict(node) for node in MAINTENANCE_READINESS_NODES]


def get_maintenance_readiness_template(raw_key):
    key = (raw_key or '').strip().lower()
    for template in MAINTENANCE_READINESS_NODES:
        if template['key'] == key:
            return dict(template)
    return None


def is_maintenance_readiness_node(node):
    readiness_titles = {template['title'] for template in MAINTENANCE_READINESS_NODES}
    return not node.is_note and not node.template_id and not node.code_id and (node.title or '').strip().upper() in readiness_titles


def maintenance_nodes_overlapping(first_day, last_day):
    return MaintenancePlanNode.objects.filter(plan_date__lte=last_day).filter(
        Q(end_date__gte=first_day) | Q(end_date__isnull=True, plan_date__gte=first_day)
    )


def maintenance_node_datetimes(node):
    start = datetime.combine(node.plan_date, node.start_time)
    end = datetime.combine(node.end_date or node.plan_date, node.end_time)
    if node.end_time == time(0, 0):
        end += timedelta(days=1)
    return start, end


def serialize_maintenance_plan_node(node, timeline, view_date=None):
    view_date = view_date or node.plan_date
    end_date = node.end_date or node.plan_date
    readiness = is_maintenance_readiness_node(node)
    start_dt, end_dt = maintenance_node_datetimes(node)
    visible_start_dt = max(start_dt, datetime.combine(view_date, time(SCHEDULE_START_HOUR)))
    visible_end_dt = min(end_dt, datetime.combine(view_date + timedelta(days=1), time(0, 0)))
    visible_start = node.start_time if readiness else visible_start_dt.time()
    visible_end = node.end_time if readiness else visible_end_dt.time()
    start_index = get_slot_index(visible_start, timeline)
    span = get_slot_span(visible_start, visible_end)
    span = max(1, min(span, (len(timeline) + 1) - start_index))
    return {
        'id': node.id,
        'plan_date': node.plan_date.isoformat(),
        'end_date': end_date.isoformat(),
        'is_end_day': view_date == end_date,
        'is_multiday': end_date != node.plan_date,
        'is_visible': readiness or visible_end_dt > visible_start_dt,
        'date_label': f'{node.plan_date:%d %b %Y} - {end_date:%d %b %Y}',
        'aircraft_id': node.aircraft_id,
        'aircraft': node.aircraft.side_number if node.aircraft else '',
        'code_id': node.code_id or '',
        'template_id': node.template_id or '',
        'title': node.display_title,
        'notes': node.notes,
        'start_label': node.start_time.strftime('%H%M'),
        'end_label': node.end_time.strftime('%H%M'),
        'start_value': node.start_time.strftime('%H:%M'),
        'end_value': node.end_time.strftime('%H:%M'),
        'color': node.color or '#f0c04c',
        'start_index': start_index,
        'span': span,
        'stack_row': 1,
        'is_readiness': readiness,
        'is_note': node.is_note,
    }


def assign_maintenance_plan_stack_rows(nodes):
    placed_nodes = []
    for node in sorted(nodes, key=lambda item: (item['start_index'], item['span'], item['id'])):
        start_index = node['start_index']
        end_index = start_index + node['span']
        stack_row = 1
        while any(
            stack_row == placed['stack_row']
            and start_index < placed['end_index']
            and end_index > placed['start_index']
            for placed in placed_nodes
        ):
            stack_row += 1
        node['stack_row'] = stack_row
        placed_nodes.append({
            'stack_row': stack_row,
            'start_index': start_index,
            'end_index': end_index,
        })
    return nodes


def build_maintenance_readiness_schedule_items(selected_date, timeline, readiness_nodes=None):
    nodes = readiness_nodes if readiness_nodes is not None else get_maintenance_readiness_nodes_for_date(selected_date)
    items = []
    for node in nodes:
        serialized_node = serialize_maintenance_plan_node(node, timeline)
        aircraft_label = node.aircraft.side_number if node.aircraft else serialized_node['aircraft']
        title = serialized_node['title']
        node_line = f'{title} {aircraft_label}'.strip()
        items.append({
            'kind': 'maintenance_readiness',
            'id': node.id,
            'lane': ScheduleAssignment.MAINTENANCE,
            'title': node_line,
            'node_line': node_line,
            'raw_title': title,
            'subtitle': aircraft_label,
            'color': serialized_node['color'],
            'start_index': serialized_node['start_index'],
            'span': serialized_node['span'],
            'start_label': serialized_node['start_label'],
            'end_label': serialized_node['end_label'],
            'start_value': serialized_node['start_value'],
            'end_value': serialized_node['end_value'],
            'pilot_id': '',
            'pilot_name': '',
            'secondary_pilot_id': '',
            'secondary_pilot_name': '',
            'is_grouped': False,
            'group_key': '',
            'group_label': '',
            'group_display': ScheduleAssignment.STACKED,
            'group_order': 0,
            'vertical_row': 1,
            'group_count': 1,
            'is_overlayed': False,
            'qualification_rank': 0,
            'code_id': '',
            'code_type': 'maintenance_readiness',
            'is_planned_flow': False,
            'is_sniv': False,
            'is_maintenance_readiness': True,
            'has_brief_debrief': False,
            'brief_slots': 0,
            'brief_hours': 0,
            'debrief_slots': 0,
            'debrief_hours': 0,
            'brief_start_index': 0,
            'brief_span': 0,
            'brief_width_percent': 0,
            'debrief_start_index': 0,
            'debrief_span': 0,
            'debrief_width_percent': 0,
            'brief_debrief_opacity': 0.45,
            'airspace_subselection_id': '',
            'airspace_subselection_ids': [],
            'airspace_subselection_ids_csv': '',
            'airspace_status': '',
            'airspace_status_label': '',
            'external_agency_id': '',
            'external_status_id': '',
            'external_poc_name': '',
            'external_poc_number': '',
            'external_poc_email': '',
            'departure_airport': '',
            'arrival_airport': '',
            'start_weather': '',
            'end_weather': '',
            'start_weather_label': '',
            'end_weather_label': '',
            'meeting_attendees': '',
            'meeting_poc': '',
            'notes': node.notes,
            'is_compact': serialized_node['span'] <= 2,
        })
    return items


class MaintenanceControlView(LoginRequiredMixin, View):
    def get(self, request, *args, **kwargs):
        selected_date = get_selected_week_date(request)
        context = get_maintenance_page_context(request, selected_date)
        return render(request, 'events/maintenance_control.html', context)

    def post(self, request, *args, **kwargs):
        selected_date = get_selected_week_date(request)
        return handle_maintenance_aircraft_add(request, selected_date, view_mode='schedule')


class MaintenanceMonthView(LoginRequiredMixin, View):
    def get(self, request, *args, **kwargs):
        selected_month = get_selected_month(request).replace(day=1)
        return render(request, 'events/maintenance_month.html', build_maintenance_month_context(selected_month, request.user))


class MaintenanceParkingPlanView(LoginRequiredMixin, View):
    def get(self, request, *args, **kwargs):
        selected_date = get_selected_week_date(request)
        context = get_maintenance_page_context(request, selected_date, view_mode='parking')
        return render(request, 'events/maintenance_control.html', context)


class MaintenanceStatusBoardView(LoginRequiredMixin, View):
    def get(self, request, *args, **kwargs):
        selected_date = get_selected_week_date(request)
        context = get_maintenance_page_context(request, selected_date, view_mode='status')
        return render(request, 'events/maintenance_control.html', context)

    def post(self, request, *args, **kwargs):
        selected_date = get_maintenance_board_date_from_request(request)
        return handle_maintenance_aircraft_add(request, selected_date, view_mode='status')


@method_decorator(require_POST, name='dispatch')
class MaintenanceAircraftDeleteView(LoginRequiredMixin, View):
    def post(self, request, pk, *args, **kwargs):
        selected_date = get_maintenance_board_date_from_request(request)
        if not can_edit_maintenance_control(request.user):
            messages.error(request, 'Only admins can delete aircraft.')
            return redirect(f'{reverse("events:maintenance-status-board")}?week={selected_date.isoformat()}')
        if not can_edit_maintenance_status_board(request.user, selected_date):
            messages.error(request, 'Old status boards are read-only.')
            return redirect(f'{reverse("events:maintenance-status-board")}?week={selected_date.isoformat()}')

        aircraft = get_object_or_404(MaintenanceAircraft, pk=pk)
        with transaction.atomic():
            MaintenanceAircraftDailyStatus.objects.filter(aircraft=aircraft, board_date__gte=selected_date).delete()
            aircraft.is_active = False
            aircraft.save(update_fields=['is_active', 'updated_at'])
        return redirect(f'{reverse("events:maintenance-status-board")}?week={selected_date.isoformat()}')


@method_decorator(require_POST, name='dispatch')
class MaintenanceAircraftMoveView(LoginRequiredMixin, View):
    def post(self, request, *args, **kwargs):
        if not can_edit_maintenance_control(request.user):
            return JsonResponse({'error': 'Only admins can move aircraft on the parking board.'}, status=403)

        location_map = get_maintenance_location_map()
        target_location = request.POST.get('location_key', '')
        if target_location not in location_map:
            return JsonResponse({'error': 'Choose a valid parking location.'}, status=400)

        selected_date = get_maintenance_board_date_from_request(request)
        ensure_maintenance_status_board_for_date(selected_date)
        aircraft = get_object_or_404(MaintenanceAircraft, pk=request.POST.get('aircraft_id'))
        status = get_object_or_404(MaintenanceAircraftDailyStatus, aircraft=aircraft, board_date=selected_date)
        source_location = status.location_key if status.location_key in location_map else MaintenanceAircraft.LOCATION_POOL
        displaced_status = None

        with transaction.atomic():
            if location_map[target_location]['single']:
                displaced_status = (
                    MaintenanceAircraftDailyStatus.objects
                    .select_for_update()
                    .filter(board_date=selected_date, location_key=target_location, aircraft__isnull=False)
                    .exclude(aircraft=aircraft)
                    .first()
                )
                if displaced_status:
                    displaced_status.location_key = source_location
                    displaced_status.save(update_fields=['location_key', 'updated_at'])

            status = MaintenanceAircraftDailyStatus.objects.select_for_update().get(pk=status.pk)
            status.location_key = target_location
            status.save(update_fields=['location_key', 'updated_at'])

        status.refresh_from_db()
        if displaced_status:
            displaced_status.refresh_from_db()

        return JsonResponse({
            'ok': True,
            'aircraft': serialize_maintenance_aircraft(status, location_map),
            'source_location': source_location,
            'target_location': target_location,
            'displaced_aircraft': (
                serialize_maintenance_aircraft(displaced_status, location_map)
                if displaced_status else None
            ),
            'updated_at': timezone.localtime(status.updated_at).strftime('%Y-%m-%d %H:%M JST'),
        })


@method_decorator(require_POST, name='dispatch')
class MaintenanceAircraftUpdateView(LoginRequiredMixin, View):
    @transaction.atomic
    def post(self, request, *args, **kwargs):
        if not can_edit_maintenance_control(request.user):
            return JsonResponse({'error': 'Only admins can edit aircraft status.'}, status=403)

        selected_date = get_maintenance_board_date_from_request(request)
        if not can_edit_maintenance_status_board(request.user, selected_date):
            return JsonResponse({'error': 'Old status boards are read-only.'}, status=403)
        ensure_maintenance_status_board_for_date(selected_date)
        aircraft = get_object_or_404(MaintenanceAircraft, pk=request.POST.get('aircraft_id'))
        status = get_object_or_404(MaintenanceAircraftDailyStatus, aircraft=aircraft, board_date=selected_date)
        field = (request.POST.get('field') or '').strip()
        value = (request.POST.get('value') or '').strip()
        text_fields = {
            'side_number': 12,
            'buno': 24,
            'loadout': 120,
            **{field: 40 for field in MAINTENANCE_PERFORMANCE_FIELDS},
            'last_flown': 40,
            'preservation': 80,
            'notes': None,
        }

        if field == 'state':
            valid_states = {state for state, _label in MaintenanceAircraft.STATE_CHOICES}
            if value not in valid_states:
                return JsonResponse({'error': 'Choose a valid aircraft category.'}, status=400)
            status.state = value
        elif field in text_fields:
            max_length = text_fields[field]
            if field == 'side_number':
                if not value:
                    return JsonResponse({'error': 'Side number is required.'}, status=400)
                if MaintenanceAircraft.objects.filter(side_number__iexact=value).exclude(pk=aircraft.pk).exists():
                    return JsonResponse({'error': f'Aircraft {value} is already on the board.'}, status=400)
            if field == 'last_flown' and value:
                parsed_last_flown = parse_maintenance_last_flown(value)
                if not parsed_last_flown:
                    return JsonResponse({'error': 'Use a valid Last Flown date, such as 2026-08-31 or 31-Aug-26.'}, status=400)
                value = parsed_last_flown.strftime('%d-%b-%y')
            if max_length:
                value = value[:max_length]
            previous_value = getattr(status, field)
            setattr(status, field, value)
        else:
            return JsonResponse({'error': 'Choose a valid aircraft field.'}, status=400)

        identity_fields = {'side_number', 'buno'}
        if field in MAINTENANCE_PERFORMANCE_FIELDS:
            if selected_date == timezone.localdate():
                setattr(aircraft, field, value)
                aircraft.save(update_fields=[field, 'updated_at'])
            MaintenanceAircraftDailyStatus.objects.filter(
                aircraft=aircraft, board_date__gt=selected_date, **{field: previous_value},
            ).update(**{field: value})
        if field in identity_fields:
            setattr(aircraft, field, value)
            aircraft.save(update_fields=[field, 'updated_at'])
            MaintenanceAircraftDailyStatus.objects.filter(
                aircraft=aircraft,
                board_date__gt=selected_date,
            ).update(**{field: value})

        status.save(update_fields=[field, 'updated_at'])
        return JsonResponse({
            'ok': True,
            'aircraft': serialize_maintenance_aircraft(status),
            'updated_at': timezone.localtime(status.updated_at).strftime('%Y-%m-%d %H:%M JST'),
        })


@method_decorator(require_POST, name='dispatch')
class MaintenanceAircraftReorderView(LoginRequiredMixin, View):
    def post(self, request, *args, **kwargs):
        if not can_edit_maintenance_control(request.user):
            return JsonResponse({'error': 'Only admins can move aircraft on the status board.'}, status=403)

        selected_date = get_maintenance_board_date_from_request(request)
        if not can_edit_maintenance_status_board(request.user, selected_date):
            return JsonResponse({'error': 'Old status boards are read-only.'}, status=403)
        ensure_maintenance_status_board_for_date(selected_date)
        aircraft = get_object_or_404(MaintenanceAircraft, pk=request.POST.get('aircraft_id'))
        before_aircraft_id = (request.POST.get('before_aircraft_id') or '').strip()

        with transaction.atomic():
            statuses = list(
                MaintenanceAircraftDailyStatus.objects
                .select_for_update()
                .filter(board_date=selected_date, aircraft__isnull=False)
                .order_by('order', 'side_number', 'id')
            )
            moving_status = next((status for status in statuses if status.aircraft_id == aircraft.id), None)
            if not moving_status:
                return JsonResponse({'error': 'Aircraft was not found on this status board.'}, status=404)

            statuses = [status for status in statuses if status.aircraft_id != aircraft.id]
            insert_index = len(statuses)
            if before_aircraft_id:
                try:
                    target_aircraft_id = int(before_aircraft_id)
                except (TypeError, ValueError):
                    target_aircraft_id = None
                for index, status in enumerate(statuses):
                    if status.aircraft_id == target_aircraft_id:
                        insert_index = index
                        break

            statuses.insert(insert_index, moving_status)
            ordered_ids = []
            for order, status in enumerate(statuses, start=1):
                ordered_ids.append(str(status.aircraft_id))
                if status.order != order:
                    status.order = order
                    status.save(update_fields=['order', 'updated_at'])

        return JsonResponse({
            'ok': True,
            'ordered_aircraft_ids': ordered_ids,
        })


@method_decorator(require_POST, name='dispatch')
class MaintenancePlanDropView(LoginRequiredMixin, View):
    def post(self, request, *args, **kwargs):
        if not can_manage_unit(request.user):
            return JsonResponse({'error': 'Only admins can move MX plan nodes.'}, status=403)

        selected_date = parse_date(request.POST.get('plan_date') or '')
        start_time = parse_maintenance_time(request.POST.get('start_time'))
        aircraft = get_object_or_404(MaintenanceAircraft, pk=request.POST.get('aircraft_id'))
        if not selected_date or not start_time:
            return JsonResponse({'error': 'Choose a valid aircraft and time.'}, status=400)

        node = None
        node_id = (request.POST.get('node_id') or '').strip()
        template = None
        code = None
        readiness_template = None
        is_note = request.POST.get('node_kind') == 'notes'
        if node_id:
            node = get_object_or_404(MaintenancePlanNode, pk=node_id)
            original_start, original_end = maintenance_node_datetimes(node)
            duration_minutes = max(SLOT_MINUTES, int((original_end - original_start).total_seconds() // 60))
        else:
            readiness_template = get_maintenance_readiness_template(request.POST.get('readiness_key'))
            template_id = (request.POST.get('template_id') or '').strip()
            if is_note:
                duration_minutes = 60
            elif template_id:
                template = get_object_or_404(MaintenancePlanTemplate, pk=template_id, is_active=True)
                duration_minutes = get_maintenance_template_duration(template)
            elif readiness_template:
                duration_minutes = get_maintenance_template_duration(readiness_template)
            else:
                code = get_object_or_404(
                    ScheduleCode,
                    pk=request.POST.get('code_id'),
                    code_type=ScheduleCode.MX,
                )
                duration_minutes = get_maintenance_template_duration(code)

        end_time = get_maintenance_node_end_time(selected_date, start_time, duration_minutes)
        if node:
            moved_end = datetime.combine(selected_date, start_time) + timedelta(minutes=duration_minutes)
            final_day = moved_end.date() - timedelta(days=1) if moved_end.time() == time(0, 0) else moved_end.date()
            node.plan_date = selected_date
            node.end_date = final_day if final_day != selected_date else None
            node.aircraft = aircraft
            node.start_time = start_time
            node.end_time = moved_end.time()
            node.save(update_fields=['plan_date', 'end_date', 'aircraft', 'start_time', 'end_time', 'updated_at'])
        else:
            node = MaintenancePlanNode.objects.create(
                is_note=is_note,
                plan_date=selected_date,
                aircraft=aircraft,
                template=template,
                code=code,
                title=(
                    'Notes' if is_note else readiness_template['title']
                    if readiness_template
                    else template.title if template else code.code or code.label
                ),
                notes=(
                    '' if is_note else readiness_template['notes']
                    if readiness_template
                    else template.notes if template else code.notes
                ),
                start_time=start_time,
                end_time=end_time,
                color=(
                    '#f0c04c' if is_note else readiness_template['color']
                    if readiness_template
                    else template.color if template else code.color
                ) or '#f0c04c',
                created_by=request.user,
            )

        return JsonResponse({
            'ok': True,
            'node': serialize_maintenance_plan_node(node, build_timeline(), selected_date),
        })


@method_decorator(require_POST, name='dispatch')
class MaintenancePlanResizeView(LoginRequiredMixin, View):
    def post(self, request, *args, **kwargs):
        if not can_manage_unit(request.user):
            return JsonResponse({'error': 'Only admins can resize MX plan nodes.'}, status=403)

        node = get_object_or_404(MaintenancePlanNode, pk=request.POST.get('node_id'))
        end_time = parse_maintenance_time(request.POST.get('end_time'))
        if is_maintenance_readiness_node(node):
            return JsonResponse({'error': 'Readiness markers have a start time only.'}, status=400)
        if not end_time:
            return JsonResponse({'error': 'Choose a valid ending time.'}, status=400)

        start_dt = datetime.combine(node.plan_date, node.start_time)
        end_dt = datetime.combine(node.end_date or node.plan_date, end_time)
        if end_time == time(0, 0):
            end_dt += timedelta(days=1)

        schedule_end = datetime.combine((node.end_date or node.plan_date) + timedelta(days=1), time(0, 0))
        if end_dt > schedule_end:
            return JsonResponse({'error': 'MX nodes cannot extend past midnight.'}, status=400)
        if end_dt - start_dt < timedelta(minutes=SLOT_MINUTES):
            return JsonResponse({'error': 'MX nodes must be at least 15 minutes long.'}, status=400)

        node.end_time = end_time
        node.save(update_fields=['end_time', 'updated_at'])
        return JsonResponse({
            'ok': True,
            'node': serialize_maintenance_plan_node(node, build_timeline(), parse_date(request.POST.get('view_date') or '') or node.plan_date),
        })


@method_decorator(require_POST, name='dispatch')
class MaintenancePlanUpdateView(LoginRequiredMixin, View):
    def post(self, request, *args, **kwargs):
        if not can_manage_unit(request.user):
            return JsonResponse({'error': 'Approved unit admin access is required.'}, status=403)
        node = get_object_or_404(MaintenancePlanNode, pk=request.POST.get('node_id'))
        readiness = is_maintenance_readiness_node(node)
        try:
            start_date = parse_date(request.POST.get('plan_date', node.plan_date.isoformat()))
            end_date = start_date if readiness and 'end_date' not in request.POST else parse_date(request.POST.get('end_date', (node.end_date or node.plan_date).isoformat()))
        except (TypeError, ValueError):
            return JsonResponse({'error': 'Choose valid start and end dates.'}, status=400)
        start_time = parse_maintenance_time(request.POST.get('start_time', node.start_time.strftime('%H:%M')))
        end_time = parse_maintenance_time(request.POST.get('end_time', node.end_time.strftime('%H:%M')))
        if not all((start_date, end_date, start_time, end_time)) or end_date < start_date:
            return JsonResponse({'error': 'Choose valid dates and times. The end date cannot precede the start date.'}, status=400)
        if readiness and end_date != start_date:
            return JsonResponse({'error': 'Readiness markers have a start date and time only.'}, status=400)
        node.plan_date, node.end_date = start_date, end_date if end_date != start_date else None
        node.start_time = start_time
        node.end_time = (datetime.combine(start_date, start_time) + timedelta(minutes=SLOT_MINUTES)).time() if readiness else end_time
        start, end = maintenance_node_datetimes(node)
        if not readiness and end - start < timedelta(minutes=SLOT_MINUTES):
            return JsonResponse({'error': 'MX actions must end at least 15 minutes after they start.'}, status=400)
        if 'notes' in request.POST:
            node.notes = request.POST['notes'].strip()
        node.save(update_fields=['plan_date', 'end_date', 'start_time', 'end_time', 'notes', 'updated_at'])
        return JsonResponse({'ok': True, 'node': serialize_maintenance_plan_node(node, build_timeline())})


@method_decorator(require_POST, name='dispatch')
class MaintenancePlanDeleteView(LoginRequiredMixin, View):
    def post(self, request, *args, **kwargs):
        if not can_manage_unit(request.user):
            return JsonResponse({'error': 'Only admins can delete MX plan nodes.'}, status=403)
        node = get_object_or_404(MaintenancePlanNode, pk=request.POST.get('node_id'))
        node.delete()
        return JsonResponse({'ok': True})


class MaintenancePlanTemplateManageView(LoginRequiredMixin, View):
    def get(self, request, *args, **kwargs):
        if not can_manage_unit(request.user):
            messages.error(request, 'Only admins can edit aircraft maintenance nodes.')
            return redirect('events:maintenance-control')
        return render(request, 'events/maintenance_plan_nodes.html', self.get_context(request))

    def post(self, request, *args, **kwargs):
        if not can_manage_unit(request.user):
            messages.error(request, 'Only admins can edit aircraft maintenance nodes.')
            return redirect('events:maintenance-control')

        action = request.POST.get('action', 'save_node')
        if action in ('save_category', 'delete_category'):
            category_id = request.POST.get('category_id')
            category = get_object_or_404(MaintenancePlanCategory, pk=category_id) if category_id else None
            if action == 'delete_category':
                if not category:
                    return JsonResponse({'error': 'Choose a category.'}, status=400)
                category.delete()
                return redirect('events:maintenance-plan-nodes')
            category_form = MaintenancePlanCategoryForm(request.POST, instance=category)
            if category_form.is_valid():
                category_form.save()
                return redirect('events:maintenance-plan-nodes')
            return render(request, 'events/maintenance_plan_nodes.html', self.get_context(request, category_form=category_form))

        template_id = request.POST.get('template_id')
        template = get_object_or_404(MaintenancePlanTemplate, pk=template_id) if template_id else None
        form = MaintenancePlanTemplateForm(request.POST, instance=template)
        if form.is_valid():
            form.save()
            return redirect('events:maintenance-plan-nodes')
        return render(request, 'events/maintenance_plan_nodes.html', self.get_context(request, form=form, editing_template=template))

    def get_context(self, request, form=None, editing_template=None, category_form=None):
        if not editing_template:
            editing_template = self.get_optional_template(request.GET.get('template'))
        return {
            'form': form or MaintenancePlanTemplateForm(instance=editing_template),
            'editing_template': editing_template,
            'templates': MaintenancePlanTemplate.objects.filter(is_active=True).select_related('category').order_by('category__name', 'order', 'title'),
            'categories': MaintenancePlanCategory.objects.all(),
            'category_form': category_form or MaintenancePlanCategoryForm(),
        }

    @staticmethod
    def get_optional_template(raw_pk):
        if not raw_pk:
            return None
        try:
            return MaintenancePlanTemplate.objects.get(pk=raw_pk)
        except (MaintenancePlanTemplate.DoesNotExist, TypeError, ValueError):
            return None


@method_decorator(require_POST, name='dispatch')
class MaintenancePlanTemplateDeleteView(LoginRequiredMixin, View):
    def post(self, request, pk, *args, **kwargs):
        if not can_manage_unit(request.user):
            messages.error(request, 'Only admins can remove aircraft maintenance nodes.')
            return redirect('events:maintenance-control')

        template = get_object_or_404(MaintenancePlanTemplate, pk=pk)
        template.is_active = False
        template.save(update_fields=['is_active', 'updated_at'])
        return redirect('events:maintenance-plan-nodes')


def build_maintenance_control_context(selected_date, user=None):
    rollover_maintenance_status_board_if_due()
    location_map = get_maintenance_location_map()
    daily_statuses = ensure_maintenance_status_board_for_date(selected_date)
    serialized_aircraft = [serialize_maintenance_aircraft(item, location_map) for item in daily_statuses]
    aircraft_by_location = get_maintenance_aircraft_by_location(serialized_aircraft, location_map)
    latest_aircraft = max(daily_statuses, key=lambda item: item.updated_at, default=None)
    parking_lines = []
    for line in MAINTENANCE_PARKING_LINES:
        spots = []
        for spot_number in line['spots']:
            location_key = get_maintenance_spot_key(line['slug'], spot_number)
            spot_aircraft = aircraft_by_location.get(location_key, [])
            spots.append({
                'key': location_key,
                'number': spot_number,
                'aircraft': spot_aircraft[0] if spot_aircraft else None,
                'label': location_map[location_key]['label'],
            })
        parking_lines.append({
            'slug': line['slug'],
            'name': line['name'],
            'spots': spots,
        })
    parking_areas = [
        {
            **area,
            'aircraft': aircraft_by_location.get(area['key'], []),
            'label': location_map[area['key']]['label'],
        }
        for area in get_maintenance_parking_areas()
    ]
    timeline = build_timeline()
    plan_nodes = [
        serialize_maintenance_plan_node(node, timeline, selected_date)
        for node in maintenance_nodes_overlapping(selected_date, selected_date)
        .select_related('aircraft', 'code', 'template')
    ]
    plan_nodes_by_aircraft = {}
    plan_nodes = [node for node in plan_nodes if node['is_visible']]
    for node in plan_nodes:
        plan_nodes_by_aircraft.setdefault(node['aircraft_id'], []).append(node)
    for nodes in plan_nodes_by_aircraft.values():
        assign_maintenance_plan_stack_rows(nodes)
    mx_templates = list(
        MaintenancePlanTemplate.objects
        .filter(is_active=True)
        .select_related('category')
        .order_by('order', 'title')
    )
    mx_template_groups = [
        {'name': category.name, 'templates': [template for template in mx_templates if template.category_id == category.pk]}
        for category in MaintenancePlanCategory.objects.all()
    ]
    mx_template_groups.insert(0, {
        'name': 'Repair Nodes', 'templates': [template for template in mx_templates if not template.category_id],
    })

    return {
        'parking_last_updated': (
            timezone.localtime(latest_aircraft.updated_at).strftime('%Y-%m-%d %H:%M JST')
            if latest_aircraft else timezone.localtime().strftime('%Y-%m-%d %H:%M JST')
        ),
        'can_edit_maintenance': can_edit_maintenance_control(user),
        'maintenance_state_choices': [
            (state, dict(MaintenanceAircraft.STATE_CHOICES).get(state, state))
            for state in MAINTENANCE_STATE_CATEGORY_ORDER
        ],
        'maintenance_aircraft': serialized_aircraft,
        'maintenance_aircraft_tally': get_maintenance_aircraft_tally(serialized_aircraft=serialized_aircraft),
        'maintenance_aircraft_categories': build_maintenance_aircraft_categories(serialized_aircraft),
        'loadout_cells': range(30),
        'parking_lines': parking_lines,
        'parking_areas': parking_areas,
        'off_station_area': parking_areas[0],
        'parking_hangars': parking_areas[1:],
        'parking_pool': {
            'key': MaintenanceAircraft.LOCATION_POOL,
            'name': 'Status Board Pool',
            'aircraft': aircraft_by_location.get(MaintenanceAircraft.LOCATION_POOL, []),
        },
        'status_aircraft': serialized_aircraft,
        'maintenance_timeline': timeline,
        'maintenance_plan_rows': [
            {
                'aircraft': item,
                'nodes': plan_nodes_by_aircraft.get(item['id'], []),
                'row_count': max(
                    [node.get('stack_row', 1) for node in plan_nodes_by_aircraft.get(item['id'], [])] + [1]
                ),
            }
            for item in serialized_aircraft
            if item['aircraft_id']
        ],
        'maintenance_plan_slot_count': len(timeline),
        'maintenance_mx_templates': mx_templates,
        'maintenance_mx_template_groups': mx_template_groups,
        'maintenance_readiness_templates': get_maintenance_readiness_templates(),
    }


def build_maintenance_month_context(month_start, user=None):
    month_start = month_start.replace(day=1)
    previous_month = add_months(month_start, -1)
    next_month = add_months(month_start, 1)
    calendar_weeks = build_maintenance_month_schedule(month_start)
    serialized_aircraft = [
        serialize_maintenance_aircraft(status)
        for status in ensure_maintenance_status_board_for_date(timezone.localdate())
        if status.aircraft_id
    ]
    return {
        'month_label': month_start.strftime('%B %Y'),
        'selected_month': month_start.strftime('%Y-%m'),
        'previous_month': previous_month.strftime('%Y-%m'),
        'next_month': next_month.strftime('%Y-%m'),
        'calendar_weeks': calendar_weeks,
        'can_edit_maintenance': can_edit_maintenance_control(user),
        'maintenance_aircraft': serialized_aircraft,
        'maintenance_readiness_templates': get_maintenance_readiness_templates(),
        'maintenance_plan_drop_url': reverse('events:maintenance-plan-drop'),
        'maintenance_plan_update_url': reverse('events:maintenance-plan-update'),
        'maintenance_plan_delete_url': reverse('events:maintenance-plan-delete'),
        'back_to_schedule_url': f'{reverse("events:maintenance-control")}?week={timezone.localdate().isoformat()}',
        'maintenance_month_url': f'{reverse("events:maintenance-month")}?month={month_start.strftime("%Y-%m")}',
        'maintenance_control_url': f'{reverse("events:maintenance-control")}?week={timezone.localdate().isoformat()}',
        'maintenance_parking_url': f'{reverse("events:maintenance-parking-plan")}?week={timezone.localdate().isoformat()}',
        'maintenance_status_url': f'{reverse("events:maintenance-status-board")}?week={timezone.localdate().isoformat()}',
        'maintenance_aircraft_tally': get_maintenance_aircraft_tally(serialized_aircraft=serialized_aircraft),
    }


def build_maintenance_month_schedule(month_start):
    month_calendar = calendar.Calendar(firstweekday=0)
    month_weeks = month_calendar.monthdatescalendar(month_start.year, month_start.month)
    first_day = month_weeks[0][0]
    last_day = month_weeks[-1][-1]
    nodes_by_date = {}
    nodes = (
        maintenance_nodes_overlapping(first_day, last_day)
        .select_related('aircraft', 'template', 'code')
        .order_by('plan_date', 'start_time', 'aircraft__side_number', 'title')
    )
    for node in nodes:
        day = max(first_day, node.plan_date)
        while day <= min(last_day, node.end_date or node.plan_date):
            serialized = serialize_maintenance_month_node(node)
            serialized['is_end_day'] = day == (node.end_date or node.plan_date)
            nodes_by_date.setdefault(day, []).append(serialized)
            day += timedelta(days=1)

    weeks = []
    today = timezone.localdate()
    for week in month_weeks:
        week_days = []
        for day in week:
            week_days.append({
                'date': day,
                'day_number': day.day,
                'is_current_month': day.month == month_start.month,
                'is_today': day == today,
                'url': f'{reverse("events:maintenance-control")}?week={day.isoformat()}',
                'nodes': nodes_by_date.get(day, []),
            })
        weeks.append(week_days)
    return weeks


def serialize_maintenance_month_node(node):
    is_readiness = is_maintenance_readiness_node(node)
    return {
        'id': node.id,
        'plan_date': node.plan_date.isoformat(),
        'end_date': (node.end_date or node.plan_date).isoformat(),
        'date_label': f'{node.plan_date:%d %b %Y} - {node.end_date or node.plan_date:%d %b %Y}',
        'aircraft_id': node.aircraft_id,
        'title': node.display_title,
        'aircraft': node.aircraft.side_number if node.aircraft else '',
        'time': (
            node.start_time.strftime('%H%M') if is_readiness
            else f'{node.start_time.strftime("%H%M")}-{node.end_time.strftime("%H%M")}'
        ),
        'start_value': node.start_time.strftime('%H:%M'),
        'end_value': node.end_time.strftime('%H:%M'),
        'color': node.color or '#f0c04c',
        'notes': node.notes,
        'is_readiness': is_readiness,
    }


@method_decorator(require_POST, name='dispatch')
class WorkingFlightScheduleCellUpdateView(LoginRequiredMixin, View):
    def post(self, request, *args, **kwargs):
        raw_date = request.POST.get('date', '')
        selected_date = parse_date(raw_date)
        if not selected_date:
            return JsonResponse({'error': 'Invalid working schedule date.'}, status=400)

        section = request.POST.get('section', '')
        field_name = request.POST.get('field', '')
        row_key = normalize_working_cell_value(request.POST.get('row_key', ''))[:120]
        valid_fields = {key for key, _label in WORKING_SCHEDULE_COLUMNS.get(section, ())}
        if section not in WORKING_SCHEDULE_COLUMNS or field_name not in valid_fields or not row_key:
            return JsonResponse({'error': 'Invalid working schedule cell.'}, status=400)
        if section == WorkingFlightScheduleCell.FLIGHTS and field_name == 'note_references':
            return JsonResponse({'error': 'Flight note references update from grouped notes.'}, status=400)

        if section == WorkingFlightScheduleCell.PERFORMANCE:
            allowed = WORKING_FOOTER_AIRCRAFT if row_key in ('aircraft-1', 'aircraft-2', 'aircraft-3', 'aircraft-4') else (
                (*WORKING_FOOTER_CONDITIONS, *WORKING_FOOTER_PERFORMANCE, *WORKING_FOOTER_NOTES) if row_key == 'daily' else ()
            )
            if field_name not in {key for key, _label in allowed}:
                return JsonResponse({'error': 'Invalid daily performance cell.'}, status=400)

        value = normalize_working_cell_value(request.POST.get('value', ''))
        if section == WorkingFlightScheduleCell.FLIGHTS and field_name == 'sbtp':
            value = format_working_sbtp(value)
        if section == WorkingFlightScheduleCell.FLIGHTS and field_name in WORKING_FLIGHT_TIME_FIELDS:
            value = normalize_working_military_time(value)
        original_value = normalize_working_cell_value(request.POST.get('original_value', ''))
        if section == WorkingFlightScheduleCell.FLIGHTS and field_name == 'sbtp':
            original_value = format_working_sbtp(original_value)
        if section == WorkingFlightScheduleCell.PERFORMANCE:
            original_value = ''
        related_cells = {}
        if section == WorkingFlightScheduleCell.FLIGHTS and field_name == 'event':
            original_callsign = working_callsign_for_event(value)
            callsign_edit = WorkingFlightScheduleCell.objects.filter(
                schedule_date=selected_date, section=section, row_key=row_key, field_name='callsign',
            ).first()
            callsign_value = normalize_working_cell_value(callsign_edit.value) if callsign_edit else original_callsign
            related_cells['callsign'] = {
                'value': callsign_value, 'original_value': original_callsign,
                'edited': callsign_value != original_callsign,
            }
        if section == WorkingFlightScheduleCell.FLIGHTS and field_name == 'completed':
            if value not in ('', 'yes', 'no'):
                return JsonResponse({'error': 'Choose completed or not completed.'}, status=400)
            assignment_id = row_key.removeprefix('flight-') if row_key.startswith('flight-') else ''
            assignment = (
                ScheduleAssignment.objects.select_related('code')
                .filter(pk=int(assignment_id), schedule_date=selected_date)
                .first()
                if assignment_id.isdigit() else None
            )
            if not assignment or not is_flight_event_assignment(assignment):
                return JsonResponse({'error': 'This flight is no longer on the working schedule.'}, status=400)
            original_value = ''
        if value == original_value:
            WorkingFlightScheduleCell.objects.filter(
                schedule_date=selected_date,
                section=section,
                row_key=row_key,
                field_name=field_name,
            ).delete()
        else:
            WorkingFlightScheduleCell.objects.update_or_create(
                schedule_date=selected_date, section=section, row_key=row_key, field_name=field_name,
                defaults={'original_value': original_value, 'value': value, 'edited_by': request.user},
            )
        data = {'ok': True, 'edited': value != original_value, 'value': value, 'related_cells': related_cells}
        if section == WorkingFlightScheduleCell.FLIGHTS and field_name == 'aircraft':
            edits = {(edit.section, edit.row_key, edit.field_name): edit
                     for edit in WorkingFlightScheduleCell.objects.filter(schedule_date=selected_date)}
            rows = build_working_aircraft_footer_rows(selected_date, get_assignments_for_schedule_date(selected_date),
                                                      edits, build_working_aircraft_options(selected_date))
            data['aircraft_rows_html'] = render_to_string('events/partials/working_aircraft_rows.html',
                {'aircraft_rows': rows, 'can_manage_unit': can_manage_unit(request.user)}, request=request)
        return JsonResponse(data)


class DailyScheduleWordView(LoginRequiredMixin, View):
    def get(self, request, *args, **kwargs):
        selected_date = get_selected_week_date(request)
        schedule_codes = list(ScheduleCode.objects.filter(is_active=True))
        assignments = get_assignments_for_schedule_date(selected_date)
        created_recurring_assignments = ensure_recurring_planned_flow_assignments(
            selected_date,
            schedule_codes,
            assignments,
            request.user,
        )
        if created_recurring_assignments:
            assignments = get_assignments_for_schedule_date(selected_date)
        meetings = DefaultMeeting.objects.filter(is_active=True)
        document = build_daily_schedule_docx(selected_date, assignments, meetings)
        filename = f'{current_unit().name}-Daily-Schedule-{selected_date.isoformat()}.docx'
        response = HttpResponse(
            document,
            content_type='application/vnd.openxmlformats-officedocument.wordprocessingml.document',
        )
        response['Content-Disposition'] = f'attachment; filename="{filename}"'
        return response


class EventArchiveView(LoginRequiredMixin, View):
    def get(self, request, *args, **kwargs):
        archive_finished_events()
        events = Event.objects.filter(is_archived=True).order_by('-start_time', '-created_at')

        return render(request, 'events/event_list.html', {
            'event_groups': group_events_by_date(events),
            'is_archive': True,
        })


class MonthlyScheduleView(LoginRequiredMixin, View):
    def get(self, request, *args, **kwargs):
        return render(request, 'events/month.html', self.get_context(request))

    def post(self, request, *args, **kwargs):
        if not can_manage_unit(request.user):
            messages.error(request, 'Only admins can add monthly categories.')
            return redirect('events:month')
        if request.POST.get('form_type') != 'monthly_category':
            return redirect('events:month')

        selected_month = request.POST.get('month') or timezone.localdate().strftime('%Y-%m')
        form = MonthlyNodeCategoryForm(request.POST)
        if form.is_valid():
            form.save()
            return redirect(f'{reverse("events:month")}?month={selected_month}')

        return render(request, 'events/month.html', self.get_context(request, category_form=form, raw_month=selected_month))

    def get_context(self, request, category_form=None, raw_month=None):
        selected_month = get_month_from_raw(raw_month) if raw_month else get_selected_month(request)
        month_start = selected_month.replace(day=1)
        previous_month = add_months(month_start, -1)
        next_month = add_months(month_start, 1)
        calendar_weeks = build_month_schedule(month_start)
        custom_categories = build_monthly_node_category_sections()

        return {
            'calendar_weeks': calendar_weeks,
            'month_label': month_start.strftime('%B %Y'),
            'selected_month': month_start.strftime('%Y-%m'),
            'previous_month': previous_month.strftime('%Y-%m'),
            'next_month': next_month.strftime('%Y-%m'),
            'exercise_calendar_nodes': build_monthly_exercise_calendar_nodes(month_start),
            'preset_nodes': MonthlyFlowPreset.objects.filter(is_active=True, node_type=MonthlyFlowPreset.FLIGHT_WINDOW),
            'exercise_preset_nodes': MonthlyFlowPreset.objects.filter(is_active=True, node_type=MonthlyFlowPreset.EVENT),
            'frag_nodes': MonthlyFlightFlow.objects.filter(month=month_start, node_type=MonthlyFlightFlow.FRAG).order_by('flow_date', 'start_time'),
            'custom_monthly_categories': custom_categories,
            'monthly_category_form': category_form or MonthlyNodeCategoryForm(),
            'external_agencies': get_external_agencies_for_shop(ExternalAgency.SHOP_S3),
            'external_statuses': get_external_agency_statuses(),
        }


class MonthlyDayAvailabilityView(LoginRequiredMixin, View):
    def get(self, request, *args, **kwargs):
        selected_date = parse_date(request.GET.get('date', ''))
        if not selected_date:
            return JsonResponse({'error': 'Choose a valid date.'}, status=400)
        availability = build_monthly_day_availability(selected_date, selected_date)
        return JsonResponse(availability[selected_date])


@method_decorator(require_POST, name='dispatch')
class MonthlyNodeCategoryDeleteView(LoginRequiredMixin, View):
    def post(self, request, pk, *args, **kwargs):
        selected_month = request.POST.get('month') or timezone.localdate().strftime('%Y-%m')
        redirect_url = f'{reverse("events:month")}?month={selected_month}'

        if not can_manage_unit(request.user):
            messages.error(request, 'Only admins can delete monthly categories.')
            return redirect(redirect_url)

        category = get_object_or_404(MonthlyNodeCategory, pk=pk)
        MonthlyFlowPreset.objects.filter(
            node_type=MonthlyFlowPreset.CUSTOM,
            category=category,
        ).delete()
        MonthlyFlightFlow.objects.filter(
            node_type=MonthlyFlightFlow.CUSTOM,
            category=category,
        ).delete()
        category.delete()
        return redirect(redirect_url)


class MonthlyFlowPresetManageView(LoginRequiredMixin, View):
    NODE_TYPE_LABELS = {
        MonthlyFlowPreset.FLIGHT_WINDOW: ('Flow', 'Flows'),
        MonthlyFlowPreset.EVENT: ('Exercise Node', 'Exercise Nodes'),
        MonthlyFlowPreset.CUSTOM: ('Node', 'Custom Nodes'),
    }

    def get(self, request, *args, **kwargs):
        if not can_manage_unit(request.user):
            messages.error(request, 'Only admins can edit monthly preset nodes.')
            return redirect('events:month')
        editing_preset = self.get_optional_preset(request)
        selected_node_type = self.get_selected_node_type(request, editing_preset)
        selected_category = self.get_selected_category(request, editing_preset)
        if selected_node_type == MonthlyFlowPreset.CUSTOM and not selected_category:
            messages.error(request, 'Choose a monthly category before adding category nodes.')
            return redirect('events:month')
        return render(request, 'events/month_nodes.html', self.get_context(request, editing_preset=editing_preset, selected_node_type=selected_node_type))

    def post(self, request, *args, **kwargs):
        if not can_manage_unit(request.user):
            messages.error(request, 'Only admins can edit monthly preset nodes.')
            return redirect('events:month')

        preset = self.get_optional_preset(request)
        selected_node_type = self.get_selected_node_type(request, preset)
        selected_category = self.get_selected_category(request, preset)
        if selected_node_type == MonthlyFlowPreset.CUSTOM and not selected_category:
            messages.error(request, 'Choose a monthly category before adding category nodes.')
            return redirect('events:month')
        post_data = request.POST.copy()
        form_prefix = self.get_preset_form_prefix(preset) if preset else None
        if form_prefix:
            post_data[f'{form_prefix}-node_type'] = selected_node_type
            if selected_category:
                post_data[f'{form_prefix}-category'] = str(selected_category.pk)
        else:
            post_data['node_type'] = selected_node_type
            if selected_category:
                post_data['category'] = str(selected_category.pk)
        form = MonthlyFlowPresetForm(post_data, instance=preset, locked_node_type=selected_node_type, locked_category=selected_category, prefix=form_prefix)
        if form.is_valid():
            form.save()
            return redirect(self.get_node_type_url(selected_node_type, selected_category))
        if preset:
            return render(request, 'events/month_nodes.html', self.get_context(request, editing_preset=preset, edit_form=form, selected_node_type=selected_node_type, selected_category=selected_category))
        return render(request, 'events/month_nodes.html', self.get_context(request, form=form, selected_node_type=selected_node_type, selected_category=selected_category))

    def get_context(self, request, form=None, editing_preset=None, edit_form=None, selected_node_type=None, selected_category=None):
        if editing_preset is None:
            editing_preset = self.get_optional_preset(request)
        selected_node_type = selected_node_type or self.get_selected_node_type(request, editing_preset)
        selected_category = selected_category or self.get_selected_category(request, editing_preset)
        if form is None:
            form = MonthlyFlowPresetForm(locked_node_type=selected_node_type, locked_category=selected_category)
        singular_label, plural_label = self.get_node_type_labels(selected_node_type, selected_category)
        preset_query = MonthlyFlowPreset.objects.filter(is_active=True, node_type=selected_node_type)
        if selected_node_type == MonthlyFlowPreset.CUSTOM:
            preset_query = preset_query.filter(category=selected_category)
        else:
            preset_query = preset_query.filter(category__isnull=True)
        preset_nodes = preset_query.order_by('start_time', 'title')
        preset_rows = []
        for preset in preset_nodes:
            row_form = MonthlyFlowPresetForm(
                instance=preset,
                locked_node_type=selected_node_type,
                locked_category=selected_category,
                prefix=self.get_preset_form_prefix(preset),
            )
            is_open = bool(editing_preset and editing_preset.pk == preset.pk)
            if is_open and edit_form is not None:
                row_form = edit_form
            preset_rows.append({
                'preset': preset,
                'form': row_form,
                'is_open': is_open,
            })
        return {
            'form': form,
            'editing_preset': editing_preset,
            'preset_nodes': preset_nodes,
            'preset_rows': preset_rows,
            'selected_node_type': selected_node_type,
            'selected_node_label': plural_label,
            'selected_node_label_singular': singular_label,
            'selected_node_url': self.get_node_type_url(selected_node_type, selected_category),
            'selected_category': selected_category,
        }

    def get_optional_preset(self, request):
        raw_pk = request.GET.get('preset') or request.POST.get('preset_id')
        if raw_pk and raw_pk.isdigit():
            return get_object_or_404(MonthlyFlowPreset, pk=raw_pk)
        return None

    def get_selected_node_type(self, request, preset=None):
        if preset:
            return preset.node_type
        requested_type = request.GET.get('type') or request.POST.get('node_type') or request.POST.get('return_type')
        if requested_type in self.NODE_TYPE_LABELS:
            return requested_type
        return MonthlyFlowPreset.FLIGHT_WINDOW

    def get_selected_category(self, request, preset=None):
        if preset and preset.category_id:
            return preset.category
        raw_category = request.GET.get('category') or request.POST.get('category') or request.POST.get('return_category')
        if raw_category and str(raw_category).isdigit():
            return get_object_or_404(MonthlyNodeCategory, pk=raw_category)
        return None

    def get_node_type_labels(self, node_type, category=None):
        if node_type == MonthlyFlowPreset.CUSTOM and category:
            return category.name, f'{category.name} Nodes'
        return self.NODE_TYPE_LABELS[node_type]

    def get_node_type_url(self, node_type, category=None):
        url = f'{reverse("events:month-nodes")}?type={node_type}'
        if node_type == MonthlyFlowPreset.CUSTOM and category:
            url += f'&category={category.pk}'
        return url

    def get_preset_form_prefix(self, preset):
        return f'preset-{preset.pk}'


@method_decorator(require_POST, name='dispatch')
class MonthlyFlowPresetDeleteView(LoginRequiredMixin, View):
    def post(self, request, pk, *args, **kwargs):
        if not can_manage_unit(request.user):
            messages.error(request, 'Only admins can delete monthly preset nodes.')
            return redirect('events:month')

        preset = get_object_or_404(MonthlyFlowPreset, pk=pk)
        node_type = preset.node_type
        category = preset.category
        preset.delete()
        url = f'{reverse("events:month-nodes")}?type={node_type}'
        if node_type == MonthlyFlowPreset.CUSTOM and category:
            url += f'&category={category.pk}'
        return redirect(url)


@method_decorator(require_POST, name='dispatch')
class MonthlyFlowDropView(LoginRequiredMixin, View):
    def post(self, request, *args, **kwargs):
        if not can_manage_unit(request.user):
            return JsonResponse({'error': 'Only admins can place monthly nodes.'}, status=403)

        flow_date = parse_month_flow_date(request.POST.get('flow_date'))
        if not flow_date:
            return JsonResponse({'error': 'Choose a valid day on the calendar.'}, status=400)

        node_type = request.POST.get('node_type') or MonthlyFlightFlow.FLIGHT_WINDOW
        if not current_unit().flies_aircraft and node_type != MonthlyFlightFlow.CUSTOM:
            return JsonResponse({'error': 'Choose an S-1 through S-6 note.'}, status=400)
        if node_type == MonthlyFlightFlow.EXTERNAL_AGENCY:
            external_agency = get_object_or_404(ExternalAgency, pk=request.POST.get('external_agency_id'), is_active=True)
            if external_agency.shop != ExternalAgency.SHOP_S3:
                return JsonResponse({'error': 'S-4 external agencies only apply to the S-4 dashboard.'}, status=400)
            assignment = ScheduleAssignment.objects.create(
                schedule_date=flow_date,
                lane=ScheduleAssignment.FLIGHTS,
                start_time=time(8, 0),
                end_time=time(9, 0),
                title=external_agency.name,
                notes=build_external_agency_notes(external_agency),
                external_agency=external_agency,
                external_status=get_default_external_agency_status(),
                created_by=request.user,
            )
            return JsonResponse({'flow': serialize_weekly_external_assignment_for_month(assignment)})
        elif node_type == MonthlyFlightFlow.EVENT and not request.POST.get('preset_id'):
            flow_kwargs = {
                'node_type': MonthlyFlightFlow.EVENT,
                'category': None,
                'title': 'Exercise',
                'start_time': time(8, 0),
                'duration_minutes': 60,
                'wave_plan': '',
                'notes': '',
                'color': '#f0c04c',
                'external_agency': None,
            }
        else:
            preset = get_object_or_404(MonthlyFlowPreset, pk=request.POST.get('preset_id'), is_active=True)
            if not current_unit().flies_aircraft and (
                preset.node_type != MonthlyFlowPreset.CUSTOM
                or not preset.category
                or preset.category.name not in {label for _, label in SUPPORT_SCHEDULE_LANES}
            ):
                return JsonResponse({'error': 'Choose an S-1 through S-6 note.'}, status=400)
            if preset.node_type == MonthlyFlowPreset.EVENT:
                placed_node_type = MonthlyFlightFlow.EVENT
            elif preset.node_type == MonthlyFlowPreset.CUSTOM:
                placed_node_type = MonthlyFlightFlow.CUSTOM
            else:
                placed_node_type = MonthlyFlightFlow.FLIGHT_WINDOW
            flow_kwargs = {
                'node_type': placed_node_type,
                'category': preset.category if placed_node_type == MonthlyFlightFlow.CUSTOM else None,
                'title': preset.title,
                'start_time': preset.start_time,
                'duration_minutes': preset.duration_minutes,
                'wave_plan': preset.wave_plan if placed_node_type == MonthlyFlightFlow.FLIGHT_WINDOW else '',
                'notes': preset.notes,
                'color': preset.color,
                'external_agency': None,
            }

        if flow_kwargs['node_type'] == MonthlyFlightFlow.FLIGHT_WINDOW and monthly_flight_flow_exists_on_date(flow_date):
            return JsonResponse({'error': 'This day already has a flow. Delete it before adding another.'}, status=409)
        try:
            with transaction.atomic():
                flow = MonthlyFlightFlow.objects.create(
                    month=flow_date.replace(day=1),
                    flow_date=flow_date,
                    order=MonthlyFlightFlow.objects.filter(flow_date=flow_date).count(),
                    created_by=request.user,
                    **flow_kwargs,
                )
        except IntegrityError:
            if flow_kwargs['node_type'] == MonthlyFlightFlow.FLIGHT_WINDOW and monthly_flight_flow_exists_on_date(flow_date):
                return JsonResponse({'error': 'This day already has a flow. Delete it before adding another.'}, status=409)
            raise
        return JsonResponse({'flow': serialize_monthly_flow(flow)})


@method_decorator(require_POST, name='dispatch')
class MonthlyFlowUpdateView(LoginRequiredMixin, View):
    def post(self, request, *args, **kwargs):
        if not can_manage_unit(request.user):
            return JsonResponse({'error': 'Only admins can edit monthly nodes.'}, status=403)

        if request.POST.get('source') == 'weekly':
            assignment = get_object_or_404(
                ScheduleAssignment,
                pk=request.POST.get('flow_id'),
                external_agency__isnull=False,
            )
            flow_date = parse_month_flow_date(request.POST.get('flow_date'))
            update_fields = {'updated_at'}
            if request.POST.get('flow_date') and not flow_date:
                return JsonResponse({'error': 'Choose a valid day on the calendar.'}, status=400)
            if flow_date:
                assignment.schedule_date = flow_date
                update_fields.add('schedule_date')
            if 'start_time' in request.POST or 'end_time' in request.POST:
                start_time = parse_time_value(request.POST.get('start_time')) if request.POST.get('start_time') else assignment.start_time
                end_time = parse_time_value(request.POST.get('end_time')) if request.POST.get('end_time') else assignment.end_time
                if not start_time or not end_time:
                    return JsonResponse({'error': 'Choose a valid start and end time.'}, status=400)
                assignment.start_time = start_time
                assignment.end_time = end_time
                update_fields.update({'start_time', 'end_time'})
            if len(update_fields) > 1:
                assignment.save(update_fields=list(update_fields))
            return JsonResponse({'flow': serialize_weekly_external_assignment_for_month(assignment), 'flows': []})

        flow = get_object_or_404(MonthlyFlightFlow, pk=request.POST.get('flow_id'))
        previous_recurrence_group_key = flow.recurrence_group_key
        flow_date = parse_month_flow_date(request.POST.get('flow_date'))
        if request.POST.get('move_only') == '1':
            if not flow_date:
                return JsonResponse({'error': 'Choose a valid day on the calendar.'}, status=400)
            if flow.node_type == MonthlyFlightFlow.FLIGHT_WINDOW and monthly_flight_flow_exists_on_date(flow_date, flow.pk):
                return JsonResponse({'error': 'This day already has a flow. Delete it before moving another here.'}, status=409)
            flow.flow_date = flow_date
            flow.month = flow_date.replace(day=1)
            try:
                with transaction.atomic():
                    flow.save(update_fields=['flow_date', 'month', 'updated_at'])
            except IntegrityError:
                if flow.node_type == MonthlyFlightFlow.FLIGHT_WINDOW and monthly_flight_flow_exists_on_date(flow_date, flow.pk):
                    return JsonResponse({'error': 'This day already has a flow. Delete it before moving another here.'}, status=409)
                raise
            return JsonResponse({'flow': serialize_monthly_flow(flow), 'flows': []})

        if flow_date:
            if flow.node_type == MonthlyFlightFlow.FLIGHT_WINDOW and monthly_flight_flow_exists_on_date(flow_date, flow.pk):
                return JsonResponse({'error': 'This day already has a flow. Delete it before moving another here.'}, status=409)
            flow.flow_date = flow_date
            flow.month = flow_date.replace(day=1)

        title = (request.POST.get('title') or '').strip()
        if title:
            flow.title = title
        if flow.node_type == MonthlyFlightFlow.FRAG:
            frag_time = parse_time_value(request.POST.get('start_time'))
            poc_name = (request.POST.get('poc_name') or '').strip()
            poc_phone = (request.POST.get('poc_phone') or '').strip()
            poc_email = (request.POST.get('poc_email') or '').strip()
            if not title or not frag_time or not poc_name or not poc_phone or not poc_email:
                return JsonResponse({'error': 'Enter a title, time, POC, phone, and email.'}, status=400)
            if len(title) > 120 or len(poc_name) > 120 or len(poc_phone) > 40 or len(poc_email) > 254:
                return JsonResponse({'error': 'One or more Frag fields are too long.'}, status=400)
            try:
                validate_email(poc_email)
            except ValidationError:
                return JsonResponse({'error': 'Enter a valid email address.'}, status=400)
            flow.start_time = frag_time
            flow.poc_name = poc_name
            flow.poc_phone = poc_phone
            flow.poc_email = poc_email
            flow.save()
            return JsonResponse({'flow': serialize_monthly_flow(flow), 'flows': []})
        if flow.node_type == MonthlyFlightFlow.EXERCISE:
            start_date = parse_month_flow_date(request.POST.get('recurrence_start_date'))
            end_date = parse_month_flow_date(request.POST.get('recurrence_end_date'))
            if not start_date or not end_date:
                return JsonResponse({'error': 'Choose a start day and end day for this exercise.'}, status=400)
            if end_date < start_date:
                return JsonResponse({'error': 'Exercise end day must be on or after the start day.'}, status=400)
            flow.flow_date = start_date
            flow.month = start_date.replace(day=1)
            flow.start_time = time(0, 0)
            flow.duration_minutes = 24 * 60
            flow.wave_plan = ''
            flow.external_agency = None
            flow.is_recurring = False
            flow.recurrence_start_date = start_date
            flow.recurrence_end_date = end_date
            flow.recurrence_group_key = ''
            flow.notes = (request.POST.get('notes') or '').strip()
            color = (request.POST.get('color') or '').strip()
            if color:
                flow.color = color
            flow.save()
            return JsonResponse({'flow': serialize_monthly_flow(flow), 'flows': []})
        start_time = parse_time_value(request.POST.get('start_time'))
        end_time = parse_time_value(request.POST.get('end_time'))
        if start_time:
            flow.start_time = start_time
        if start_time and end_time:
            flow.duration_minutes = get_duration_minutes(start_time, end_time)
        elif end_time:
            flow.duration_minutes = get_duration_minutes(flow.start_time, end_time)
        if 'duration_hours' in request.POST or 'duration_minutes' in request.POST:
            try:
                duration_hours = int(request.POST.get('duration_hours') or 0)
                duration_minutes = int(request.POST.get('duration_minutes') or 0)
            except (TypeError, ValueError):
                return JsonResponse({'error': 'Choose a valid node length.'}, status=400)
            duration_total = (duration_hours * 60) + duration_minutes
            if duration_total < 15:
                return JsonResponse({'error': 'Node length must be at least 15 minutes.'}, status=400)
            flow.duration_minutes = duration_total

        if flow.node_type == MonthlyFlightFlow.FLIGHT_WINDOW and 'wave_plan' in request.POST:
            flow.wave_plan = (request.POST.get('wave_plan') or '').strip()
        elif flow.node_type != MonthlyFlightFlow.FLIGHT_WINDOW:
            flow.wave_plan = ''
        if flow.node_type == MonthlyFlightFlow.EVENT:
            flow.is_recurring = parse_checkbox_value(request.POST.get('is_recurring'))
            flow.recurrence_start_date = parse_month_flow_date(request.POST.get('recurrence_start_date')) if flow.is_recurring else None
            flow.recurrence_end_date = parse_month_flow_date(request.POST.get('recurrence_end_date')) if flow.is_recurring else None
            if flow.is_recurring:
                if not flow.recurrence_start_date or not flow.recurrence_end_date:
                    return JsonResponse({'error': 'Choose a recurring start and end date.'}, status=400)
                if flow.recurrence_end_date < flow.recurrence_start_date:
                    return JsonResponse({'error': 'Recurring end date must be on or after the start date.'}, status=400)
                flow.flow_date = flow.recurrence_start_date
                flow.month = flow.flow_date.replace(day=1)
        else:
            flow.is_recurring = False
            flow.recurrence_start_date = None
            flow.recurrence_end_date = None
            flow.recurrence_group_key = ''
        flow.notes = (request.POST.get('notes') or '').strip()
        color = (request.POST.get('color') or '').strip()
        if color:
            flow.color = color

        try:
            with transaction.atomic():
                flow.save()
        except IntegrityError:
            if flow.node_type == MonthlyFlightFlow.FLIGHT_WINDOW and monthly_flight_flow_exists_on_date(flow.flow_date, flow.pk):
                return JsonResponse({'error': 'This day already has a flow. Delete it before moving another here.'}, status=409)
            raise
        if flow.is_recurring and flow.node_type == MonthlyFlightFlow.EVENT:
            synced_flows = sync_recurring_monthly_flows(flow, request.user)
        else:
            synced_flows = clear_recurring_monthly_flows(flow, previous_recurrence_group_key)
        return JsonResponse({
            'flow': serialize_monthly_flow(flow),
            'flows': [serialize_monthly_flow(item) for item in synced_flows],
        })


class MonthlyFlightFlowManageView(LoginRequiredMixin, View):
    NODE_TYPE_LABELS = {
        MonthlyFlightFlow.FLIGHT_WINDOW: ('Flow', 'Monthly Flows'),
        MonthlyFlightFlow.EXTERNAL_AGENCY: ('External Agency', 'Monthly External Agencies'),
        MonthlyFlightFlow.EVENT: ('Exercise Node', 'Monthly Exercise Nodes'),
        MonthlyFlightFlow.EXERCISE: ('Exercise', 'Exercise Calendar'),
        MonthlyFlightFlow.FRAG: ('Frag', 'Frags'),
        MonthlyFlightFlow.CUSTOM: ('Node', 'Monthly Nodes'),
    }

    def get(self, request, *args, **kwargs):
        if not can_manage_unit(request.user):
            messages.error(request, 'Only admins can edit monthly nodes.')
            return redirect('events:month')
        return render(request, 'events/month_flows.html', self.get_context(request))

    def post(self, request, *args, **kwargs):
        if not can_manage_unit(request.user):
            messages.error(request, 'Only admins can edit monthly nodes.')
            return redirect('events:month')

        month_start = get_selected_month(request).replace(day=1)
        flow = self.get_optional_flow(request, month_start)
        selected_node_type = self.get_selected_node_type(request, flow)
        previous_recurrence_group_key = flow.recurrence_group_key if flow else ''
        post_data = request.POST.copy()
        if selected_node_type:
            post_data['node_type'] = selected_node_type
        form = MonthlyFlightFlowForm(post_data, instance=flow, month_start=month_start, locked_node_type=selected_node_type)
        if form.is_valid():
            saved_flow = form.save(commit=False)
            saved_flow.created_by = saved_flow.created_by or request.user
            try:
                with transaction.atomic():
                    saved_flow.save()
            except IntegrityError:
                if saved_flow.node_type != MonthlyFlightFlow.FLIGHT_WINDOW or not monthly_flight_flow_exists_on_date(saved_flow.flow_date, saved_flow.pk):
                    raise
                form.add_error('flow_date', 'This day already has a flow. Delete it before adding another.')
                return render(request, 'events/month_flows.html', self.get_context(request, form=form, editing_flow=flow))
            if saved_flow.is_recurring and saved_flow.node_type == MonthlyFlightFlow.EVENT:
                sync_recurring_monthly_flows(saved_flow, request.user)
            else:
                clear_recurring_monthly_flows(saved_flow, previous_recurrence_group_key)
            return redirect(self.get_month_flow_url(saved_flow.month, selected_node_type))
        return render(request, 'events/month_flows.html', self.get_context(request, form=form, editing_flow=flow))

    def get_context(self, request, form=None, editing_flow=None):
        month_start = get_selected_month(request).replace(day=1)
        previous_month = add_months(month_start, -1)
        next_month = add_months(month_start, 1)
        if editing_flow is None:
            editing_flow = self.get_optional_flow(request, month_start)
        selected_node_type = self.get_selected_node_type(request, editing_flow)
        if form is None:
            form = MonthlyFlightFlowForm(instance=editing_flow, month_start=month_start, locked_node_type=selected_node_type)
        singular_label, plural_label = self.get_node_type_labels(selected_node_type)
        flows = self.get_monthly_flows(month_start, selected_node_type)

        return {
            'form': form,
            'editing_flow': editing_flow,
            'flows': flows,
            'selected_node_type': selected_node_type or '',
            'selected_flow_label_singular': singular_label,
            'selected_flow_label': plural_label,
            'month_label': month_start.strftime('%B %Y'),
            'selected_month': month_start.strftime('%Y-%m'),
            'previous_month': previous_month.strftime('%Y-%m'),
            'next_month': next_month.strftime('%Y-%m'),
        }

    def get_optional_flow(self, request, month_start):
        raw_pk = request.GET.get('flow') or request.POST.get('flow_id')
        if raw_pk and raw_pk.isdigit():
            return get_object_or_404(MonthlyFlightFlow, pk=raw_pk)
        return None

    def get_selected_node_type(self, request, flow=None):
        if flow:
            return flow.node_type
        requested_type = request.GET.get('type') or request.POST.get('node_type') or request.POST.get('return_type')
        if requested_type in self.NODE_TYPE_LABELS:
            return requested_type
        return None

    def get_node_type_labels(self, node_type):
        if node_type in self.NODE_TYPE_LABELS:
            return self.NODE_TYPE_LABELS[node_type]
        return ('Monthly Node', 'Monthly Nodes')

    def get_monthly_flows(self, month_start, node_type=None):
        if node_type == MonthlyFlightFlow.EXERCISE:
            month_end = add_months(month_start, 1) - timedelta(days=1)
            return MonthlyFlightFlow.objects.filter(
                node_type=MonthlyFlightFlow.EXERCISE,
                recurrence_start_date__lte=month_end,
                recurrence_end_date__gte=month_start,
            ).order_by('recurrence_start_date', 'title')
        flows = MonthlyFlightFlow.objects.filter(month=month_start)
        if node_type:
            flows = flows.filter(node_type=node_type)
        return flows.order_by('flow_date', 'start_time', 'order')

    def get_month_flow_url(self, month_start, node_type=None):
        url = f'{reverse("events:month-flows")}?month={month_start.strftime("%Y-%m")}'
        if node_type:
            url += f'&type={node_type}'
        return url


@method_decorator(require_POST, name='dispatch')
class MonthlyFlightFlowDeleteView(LoginRequiredMixin, View):
    def post(self, request, pk, *args, **kwargs):
        if not can_manage_unit(request.user):
            messages.error(request, 'Only admins can delete monthly nodes.')
            return redirect('events:month')

        flow = get_object_or_404(MonthlyFlightFlow, pk=pk)
        month = flow.month.strftime('%Y-%m')
        return_type = request.POST.get('return_type') or ''
        flow.delete()
        if request.headers.get('x-requested-with') == 'XMLHttpRequest':
            return JsonResponse({'deleted': pk})
        redirect_url = f'{reverse("events:month-flows")}?month={month}'
        if return_type in MonthlyFlightFlowManageView.NODE_TYPE_LABELS:
            redirect_url += f'&type={return_type}'
        return redirect(redirect_url)


def group_events_by_date(events):
    groups = []
    current_date = None
    current_events = []

    for event in events:
        event_date = timezone.localtime(event.start_time).date()
        if event_date != current_date:
            if current_events:
                groups.append({
                    'date': current_date,
                    'events': current_events,
                })
            current_date = event_date
            current_events = []
        current_events.append(event)

    if current_events:
        groups.append({
            'date': current_date,
            'events': current_events,
        })

    return groups


def get_selected_week_date(request):
    raw_week = request.GET.get('week')
    if raw_week:
        try:
            return datetime.strptime(raw_week, '%Y-%m-%d').date()
        except ValueError:
            pass
    return timezone.localdate()


def build_working_flight_schedule_context(selected_date, user=None):
    week_start = selected_date - timedelta(days=selected_date.weekday())
    week_end = week_start + timedelta(days=6)
    assignments = get_working_schedule_assignments(selected_date, user)
    meetings = DefaultMeeting.objects.filter(is_active=True)
    aircraft_options = build_working_aircraft_options(selected_date)
    edits = {
        (edit.section, edit.row_key, edit.field_name): edit
        for edit in WorkingFlightScheduleCell.objects.filter(schedule_date=selected_date)
    }

    return {
        'selected_date': selected_date,
        'selected_date_iso': selected_date.isoformat(),
        'selected_day_label': selected_date.strftime('%A, %b %d, %Y'),
        'week_start': week_start,
        'week_end': week_end,
        'previous_week': (week_start - timedelta(days=7)).isoformat(),
        'next_week': (week_start + timedelta(days=7)).isoformat(),
        'current_week': week_start.isoformat(),
        'week_days': build_working_week_days(selected_date),
        'working_sections': build_working_schedule_sections(selected_date, assignments, meetings, edits, aircraft_options),
        'working_footer': build_working_footer(selected_date, edits, assignments, aircraft_options),
        'aircraft_options': aircraft_options,
        'working_cell_update_url': reverse('events:working-flight-schedule-cell-update'),
        'back_to_schedule_url': f'{reverse("events:home")}?week={timezone.localdate().isoformat()}',
    }


def build_working_footer(selected_date, edits, assignments=None, aircraft_options=None):
    def cells(row_key, fields):
        row = build_working_display_row(selected_date, WorkingFlightScheduleCell.PERFORMANCE, row_key, {}, edits)
        by_field = {cell['field']: cell for cell in row['cells']}
        return [dict(by_field[key], row_key=row_key) for key, _label in fields]

    return {
        'conditions': cells('daily', WORKING_FOOTER_CONDITIONS),
        'performance': cells('daily', WORKING_FOOTER_PERFORMANCE),
        'notes': cells('daily', WORKING_FOOTER_NOTES),
        'grouped_flight_notes': '\n'.join(build_working_flight_note_details(assignments or [], selected_date)['notes']),
        'range_notes': {'label': 'Range Notes', 'field': 'range_notes', 'row_key': 'daily', 'read_only': True,
                        'value': '\n'.join(build_working_airspace_details(assignments or [], selected_date)['notes'])},
        'aircraft_columns': [label for _key, label in WORKING_FOOTER_AIRCRAFT],
        'aircraft_rows': build_working_aircraft_footer_rows(selected_date, assignments or [], edits, aircraft_options or []),
    }


def build_working_aircraft_footer_rows(selected_date, assignments, edits, aircraft_options):
    by_side = {option['value']: option for option in aircraft_options}
    rows, seen = [], set()
    for entry in build_working_flight_row_entries(assignments):
        key = get_working_flight_assignment_row_key(entry['assignment'])
        edit = edits.get((WorkingFlightScheduleCell.FLIGHTS, key, 'aircraft'))
        side = normalize_working_cell_value(edit.value) if edit else ''
        if not side or side in seen:
            continue
        seen.add(side)
        source = by_side.get(side, {})
        rows.append([{'field': field, 'label': label, 'row_key': f'selected-{len(rows) + 1}',
                      'value': side if field == 'ac' else source.get(field, ''), 'read_only': True}
                     for field, label in WORKING_FOOTER_AIRCRAFT])
    # Retain previously entered manual footer rows without using them as aircraft source data.
    for number in range(1, 5):
        key = f'aircraft-{number}'
        cells = build_working_display_row(selected_date, WorkingFlightScheduleCell.PERFORMANCE, key, {}, edits)['cells']
        by_field = {cell['field']: cell for cell in cells}
        cells = [dict(by_field[field], row_key=key) for field, _label in WORKING_FOOTER_AIRCRAFT]
        if any(cell['value'] for cell in cells):
            rows.append(cells)
    while len(rows) < 4:
        rows.append([{'field': field, 'label': label, 'row_key': '', 'value': '', 'read_only': True}
                     for field, label in WORKING_FOOTER_AIRCRAFT])
    return rows


def build_working_aircraft_options(selected_date):
    statuses = ensure_maintenance_status_board_for_date(selected_date)
    state_labels = dict(MaintenanceAircraft.STATE_CHOICES)
    return [
        {
            'value': status.side_number,
            'label': f'{status.side_number} - {state_labels.get(status.state, status.state)}',
            'state': status.state,
            'state_label': state_labels.get(status.state, status.state),
            **{field: getattr(status, field) for field in MAINTENANCE_PERFORMANCE_FIELDS},
        }
        for status in statuses
        if status.aircraft_id and status.side_number
    ]


def get_working_schedule_assignments(selected_date, user=None):
    schedule_codes = list(ScheduleCode.objects.filter(is_active=True))
    assignments = get_assignments_for_schedule_date(selected_date)
    if ensure_recurring_planned_flow_assignments(selected_date, schedule_codes, assignments, user):
        assignments = get_assignments_for_schedule_date(selected_date)
    return assignments


def build_working_week_days(selected_date):
    week_start = selected_date - timedelta(days=selected_date.weekday())
    days = []
    for offset in range(7):
        current_date = week_start + timedelta(days=offset)
        days.append({
            'date': current_date,
            'iso': current_date.isoformat(),
            'label': current_date.strftime('%a'),
            'short_date': current_date.strftime('%d %b'),
            'active': current_date == selected_date,
            'url': f'{reverse("events:working-flight-schedule")}?week={current_date.isoformat()}',
        })
    return days


def build_working_schedule_sections(selected_date, assignments, meetings, edits, aircraft_options=None):
    rows_by_section = {
        WorkingFlightScheduleCell.FLIGHTS: build_working_flight_rows(assignments, selected_date),
    }
    sections = []
    for section_key, title in WORKING_SCHEDULE_SECTION_ORDER:
        columns = WORKING_SCHEDULE_COLUMNS[section_key]
        sections.append({
            'key': section_key,
            'title': title,
            'columns': [{'key': key, 'label': label} for key, label in columns],
            'rows': [
                build_working_display_row(selected_date, section_key, row['key'], row['values'], edits, aircraft_options)
                for row in rows_by_section.get(section_key, [])
            ],
        })
    return sections


def format_working_sbtp(value):
    match = re.fullmatch(r'(\d+):([0-5]\d)', value)
    if match:
        minutes = int(match[1]) * 60 + int(match[2])
        return format_sbtp_minutes(minutes)
    return value


def build_working_display_row(selected_date, section_key, row_key, values, edits, aircraft_options=None):
    if section_key == WorkingFlightScheduleCell.FLIGHTS:
        values = dict(values)
        event_edit = edits.get((section_key, row_key, 'event'))
        event_label = event_edit.value if event_edit else values.get('event', '')
        values['callsign'] = working_callsign_for_event(event_label)
    cells = []
    for field_name, label in WORKING_SCHEDULE_COLUMNS[section_key]:
        original_value = normalize_working_cell_value(values.get(field_name, ''))
        edit = edits.get((section_key, row_key, field_name))
        if section_key == WorkingFlightScheduleCell.FLIGHTS and field_name == 'note_references':
            edit = None
        value = normalize_working_cell_value(edit.value) if edit else original_value
        if section_key == WorkingFlightScheduleCell.FLIGHTS and field_name == 'sbtp':
            original_value, value = format_working_sbtp(original_value), format_working_sbtp(value)
        cell = {
            'field': field_name,
            'label': label,
            'original_value': original_value,
            'value': value,
            'edited': value != original_value,
        }
        if section_key == WorkingFlightScheduleCell.FLIGHTS and field_name == 'note_references':
            cell['read_only'] = True
        if section_key == WorkingFlightScheduleCell.FLIGHTS and field_name == 'aircraft':
            options = aircraft_options or []
            cell['input_type'] = 'aircraft_select'
            cell['aircraft_options'] = options
            cell['value_in_options'] = any(option['value'] == value for option in options)
        elif section_key == WorkingFlightScheduleCell.FLIGHTS and field_name == 'completed':
            cell['input_type'] = 'completion'
            cell['value'] = value if value in ('yes', 'no') else ''
            cell['edited'] = bool(cell['value'])
        cells.append(cell)
    return {
        'key': row_key,
        'cells': cells,
    }


def build_working_pilot_rows(assignments):
    pilot_totals = {}
    for assignment in assignments:
        if assignment.lane not in (ScheduleAssignment.FLIGHTS, ScheduleAssignment.SIMULATOR, ScheduleAssignment.PLANNED_FLOW):
            continue
        pilot_ids = get_assignment_pilot_ids(assignment)
        if not pilot_ids:
            continue
        for pilot in (assignment.pilot, assignment.secondary_pilot):
            if not pilot or pilot.id not in pilot_ids:
                continue
            totals = pilot_totals.setdefault(pilot.id, {
                'pilot': pilot,
                'event_count': 0,
                'flight_minutes': 0,
                'sim_events': 0,
            })
            totals['event_count'] += 1
            if is_flight_event_assignment(assignment):
                totals['flight_minutes'] += get_assignment_duration_minutes(assignment)
            if is_simulator_event_assignment(assignment):
                totals['sim_events'] += 1

    return [
        {
            'key': f'pilot-{item["pilot"].id}',
            'values': {
                'pilot': item['pilot'].name,
                'scheduled': f'Scheduled [{item["event_count"]}]',
                'flight_time': format_hours_short(item['flight_minutes']),
                'sim_events': str(item['sim_events']) if item['sim_events'] else '',
                'notes': '',
            },
        }
        for item in sorted(pilot_totals.values(), key=lambda value: (value['pilot'].order, value['pilot'].name))
    ]


def build_working_duty_rows(assignments, selected_date):
    rows = []
    duty_assignments = [
        assignment for assignment in assignments
        if assignment.lane == ScheduleAssignment.PLANNED_FLOW
        and assignment.code
        and assignment.code.code_type in DUTY_SNIV_CODE_TYPES
    ]
    for assignment in sorted(duty_assignments, key=lambda item: (item.start_time, item.id)):
        is_sniv = assignment.code.code_type == ScheduleCode.SNIV
        rows.append({
            'key': f'assignment-{assignment.id}',
            'values': {
                'type': 'SNIV' if is_sniv else 'DUTY',
                'name': people_for_assignment(assignment) or assignment.display_title,
                'code': code_label(assignment),
                'time': assignment_time_range(assignment, selected_date),
                'notes': clean_notes(assignment.notes),
            },
        })
    return rows


def build_working_airspace_rows(assignments, selected_date):
    rows = []
    airspace_assignments = [
        assignment for assignment in assignments
        if assignment.lane == ScheduleAssignment.AIRSPACE
        or (assignment.code and assignment.code.code_type == ScheduleCode.AIRSPACE)
    ]
    for assignment in sorted(airspace_assignments, key=lambda item: (item.start_time, item.id)):
        options = list(assignment.airspace_subselections.all())
        option_text = ', '.join(option.name for option in options)
        if not option_text and assignment.airspace_subselection:
            option_text = assignment.airspace_subselection.name
        status = dict(ScheduleAssignment.AIRSPACE_STATUS_CHOICES).get(assignment.airspace_status, '')
        rows.append({
            'key': f'assignment-{assignment.id}',
            'values': {
                'airspace': assignment.code.label if assignment.code else assignment.display_title,
                'options': option_text,
                'status': '' if status == 'Unreserved' else status,
                'time': assignment_time_range(assignment, selected_date),
                'notes': clean_notes(assignment.notes),
            },
        })
    return rows


def get_working_flight_row_key(group):
    first = group[0]
    return get_working_flight_assignment_row_key(first)


def get_working_flight_assignment_row_key(assignment):
    return f'flight-{assignment.id}'


def working_callsign_for_event(event_label):
    match = re.fullmatch(r'([0-9]+)\s*-\s*([0-9]+)', normalize_working_cell_value(event_label))
    return f'Profane {match[1]}{match[2]}' if match else ''


def build_working_flight_row_entries(assignments):
    flight_groups = group_assignments([
        assignment for assignment in assignments
        if is_flight_event_assignment(assignment)
    ])
    flight_groups = sorted(
        flight_groups,
        key=lambda group: (
            min(get_assignment_datetimes(assignment)[0] for assignment in group),
            min(assignment.id for assignment in group),
        ),
    )
    entries = []
    for event_index, group in enumerate(flight_groups, start=1):
        ordered_group = sorted(group, key=lambda item: (item.group_order, item.id))
        for row_index, assignment in enumerate(ordered_group, start=1):
            entries.append({
                'assignment': assignment,
                'event_label': f'{event_index}-{row_index}',
            })
    return entries


def route_for_assignment(assignment):
    if assignment.departure_airport or assignment.arrival_airport:
        return f'{assignment.departure_airport or "-"} / {assignment.arrival_airport or "-"}'
    return ''


def build_working_airspace_details(assignments, selected_date):
    airspaces = sorted((item for item in assignments if item.schedule_date == selected_date
        and item.lane == ScheduleAssignment.AIRSPACE and item.code and item.code.code_type == ScheduleCode.AIRSPACE),
        key=lambda item: (get_assignment_datetimes(item)[0], item.pk))
    notes, references, clearances = [], {}, {}
    for item in airspaces:
        if item.group_key and item.code.flight_clearance_id:
            titles = clearances.setdefault(item.group_key, [])
            title = item.code.flight_clearance.title
            if title not in titles:
                titles.append(title)
        if item.airspace_status not in (ScheduleAssignment.AIRSPACE_RESERVED, ScheduleAssignment.AIRSPACE_APPROVED):
            continue
        options = list(item.airspace_subselections.all())
        if not options and item.airspace_subselection:
            options = [item.airspace_subselection]
        title = ', '.join([item.code.code or item.code.label] + [option.name for option in options])
        number = len(notes) + 1
        note = f'{number}. {title}: {assignment_time_range(item, selected_date)}'
        if clean_notes(item.notes):
            note += '\n' + clean_notes(item.notes)
        notes.append(note)
        if item.group_key:
            references.setdefault(item.group_key, []).append(str(number))
    return {'notes': notes, 'references': references, 'clearances': clearances}


def build_working_flight_note_details(assignments, selected_date):
    flight_groups = {item.group_key for item in assignments
                     if item.schedule_date == selected_date and item.group_key and is_copyable_flight(item)}
    notes, references, seen = [], {}, set()
    for item in sorted(assignments, key=lambda node: (get_assignment_datetimes(node)[0], node.pk)):
        if (item.pk in seen or item.schedule_date != selected_date or item.group_key not in flight_groups
            or not is_flight_note_assignment(item)):
            continue
        seen.add(item.pk)
        text = get_note_assignment_text(item.notes)
        if not text:
            continue
        number = len(notes) + 1
        notes.append(f'{number}. {text}')
        references.setdefault(item.group_key, []).append(str(number))
    return {'notes': notes, 'references': references}


def build_working_flight_rows(assignments, selected_date):
    rows = []
    airspace_details = build_working_airspace_details(assignments, selected_date)
    note_details = build_working_flight_note_details(assignments, selected_date)
    for entry in build_working_flight_row_entries(assignments):
        assignment = entry['assignment']
        code = assignment.code
        duration_minutes = get_assignment_duration_minutes(assignment)
        rows.append({
            'key': get_working_flight_assignment_row_key(assignment),
            'values': {
                'aircraft': '',
                'event': entry['event_label'],
                'callsign': working_callsign_for_event(entry['event_label']),
                'tr': flight_code_label(assignment),
                'brief': working_brief_time_for_assignment(assignment),
                'etd_eta': assignment_time_range(assignment, selected_date),
                'route': route_for_assignment(assignment),
                'crew': people_for_assignment(assignment),
                'tmr': code.tmr if code else '',
                'mission': code.stage if code else '',
                'sbtp': format_sbtp_minutes(duration_minutes),
                'clearance': ', '.join(airspace_details['clearances'].get(assignment.group_key, [])),
                'tac': code.ip if code else '',
                'note_references': ', '.join(note_details['references'].get(assignment.group_key, [])),
                'scl': ', '.join(configuration.code for configuration in assignment.get_assigned_scls()),
                'range': ', '.join(airspace_details['references'].get(assignment.group_key, [])),
                'notes': clean_notes(assignment.notes) or (clean_notes(code.notes) if code else ''),
            },
        })
    return rows


def build_working_simulator_rows(assignments, selected_date):
    sim_assignments = [
        assignment for assignment in assignments
        if is_simulator_event_assignment(assignment)
    ]
    rows = []
    for index, group in enumerate(group_assignments(sim_assignments), start=1):
        first = group[0]
        code = first.code
        rows.append({
            'key': f'simulator-{first.group_key or first.id}',
            'values': {
                'event': f'S-{index}',
                'device': (code.device or code_label(first)) if code else first.display_title,
                'brief': working_brief_time_for_group(group),
                'etd_eta': group_time_range(group, selected_date),
                'crew': people_for_group(group),
                'tr': code.proficiency if code else '',
                'tmr': code.tmr if code else '',
                'mission': code.event if code else '',
                'notes': notes_for_group(group) or (clean_notes(code.notes) if code else ''),
            },
        })
    return rows


def build_working_meeting_rows(assignments, meetings, selected_date):
    rows = []
    for assignment in sorted(
        [item for item in assignments if item.lane == ScheduleAssignment.MEETING],
        key=lambda item: (item.start_time, item.id),
    ):
        rows.append({
            'key': f'meeting-assignment-{assignment.id}',
            'values': {
                'time': assignment_time_range(assignment, selected_date),
                'description': assignment.display_title,
                'location': assignment.departure_airport or assignment.arrival_airport,
                'personnel': assignment.meeting_attendees or people_for_assignment(assignment),
                'poc': assignment.meeting_poc,
                'notes': clean_notes(assignment.notes),
            },
        })

    meeting_override_ids = get_meeting_override_ids(assignments)
    recurring_meetings = [
        meeting for meeting in meetings
        if meeting.applies_to(selected_date) and meeting.id not in meeting_override_ids
    ]
    for meeting in recurring_meetings:
        rows.append({
            'key': f'recurring-meeting-{meeting.id}',
            'values': {
                'time': time_range(meeting.start_time, meeting.end_time),
                'description': meeting.title,
                'location': '',
                'personnel': meeting.attendees,
                'poc': meeting.poc,
                'notes': meeting.recurrence_summary,
            },
        })
    return sorted(rows, key=lambda row: row['values'].get('time', ''))


def working_brief_time_for_group(group):
    brief_slots = max([get_assignment_brief_slots(assignment) for assignment in group] or [0])
    if not brief_slots:
        return ''
    starts = [get_assignment_datetimes(assignment)[0] for assignment in group]
    brief_start = min(starts) - timedelta(minutes=brief_slots * SLOT_MINUTES)
    return brief_start.strftime('%H%M')


def working_brief_time_for_assignment(assignment):
    brief_slots = get_assignment_brief_slots(assignment)
    if not brief_slots:
        return ''
    start_dt, _end_dt = get_assignment_datetimes(assignment)
    brief_start = start_dt - timedelta(minutes=brief_slots * SLOT_MINUTES)
    return brief_start.strftime('%H%M')


def normalize_working_cell_value(value):
    text = str(value or '').replace('\r\n', '\n').replace('\r', '\n')
    return text.strip()


def parse_working_military_minutes(value):
    text = normalize_working_cell_value(value).upper()
    if not text:
        return None
    text = re.sub(r'\s*(JST|ZULU|Z)$', '', text).strip()
    if re.fullmatch(r'\d{1,2}:\d{2}', text):
        hour_text, minute_text = text.split(':', 1)
    elif re.fullmatch(r'\d{3,4}', text):
        hour_text = text[:-2]
        minute_text = text[-2:]
    else:
        return None

    try:
        hour = int(hour_text)
        minute = int(minute_text)
    except ValueError:
        return None

    if hour == 24 and minute == 0:
        return 24 * 60
    if 0 <= hour <= 23 and 0 <= minute <= 59:
        return (hour * 60) + minute
    return None


def normalize_working_military_time(value):
    text = normalize_working_cell_value(value)
    minutes = parse_working_military_minutes(text)
    if minutes is None:
        return text
    if minutes == 24 * 60:
        return '2400'
    return f'{minutes // 60:02d}{minutes % 60:02d}'


def actual_flight_duration_minutes(taxi_time, land_time):
    taxi_minutes = parse_working_military_minutes(taxi_time)
    land_minutes = parse_working_military_minutes(land_time)
    if taxi_minutes is None or land_minutes is None:
        return None
    if land_minutes <= taxi_minutes:
        land_minutes += 24 * 60
    return max(0, land_minutes - taxi_minutes)


def get_selected_month(request):
    return get_month_from_raw(request.GET.get('month'))


def get_month_from_raw(raw_month):
    if raw_month:
        try:
            return datetime.strptime(raw_month, '%Y-%m').date()
        except ValueError:
            pass
    return timezone.localdate()


def parse_month_flow_date(raw_date):
    if not raw_date:
        return None
    return parse_date(str(raw_date))


def monthly_flight_flow_exists_on_date(flow_date, exclude_pk=None):
    return MonthlyFlightFlow.objects.filter(
        node_type=MonthlyFlightFlow.FLIGHT_WINDOW,
        flow_date=flow_date,
    ).exclude(pk=exclude_pk).exists()


def parse_checkbox_value(raw_value):
    return str(raw_value or '').lower() in ('1', 'true', 'on', 'yes')


def parse_time_value(raw_time):
    if not raw_time:
        return None
    try:
        return datetime.strptime(raw_time, '%H:%M').time()
    except ValueError:
        return None


def parse_decimal_hours(raw_value):
    if raw_value in (None, ''):
        return None
    try:
        value = Decimal(str(raw_value).strip())
    except (InvalidOperation, ValueError):
        return None
    if value < 0:
        return None
    return value.quantize(Decimal('0.1'))


def format_decimal_hours(value):
    if value in (None, ''):
        return '0'
    return str(value).rstrip('0').rstrip('.')


def get_duration_minutes(start_time, end_time):
    start_minutes = (start_time.hour * 60) + start_time.minute
    end_minutes = (end_time.hour * 60) + end_time.minute
    if end_minutes <= start_minutes:
        end_minutes += 24 * 60
    return max(15, end_minutes - start_minutes)


def build_external_agency_notes(agency):
    return ''


def parse_external_agency_poc(notes):
    poc = {
        'poc_name': '',
        'poc_number': '',
        'poc_email': '',
    }
    for line in (notes or '').splitlines():
        label, _separator, value = line.partition(':')
        key = label.strip().lower()
        if key == 'poc':
            poc['poc_name'] = value.strip()
        elif key == 'phone':
            poc['poc_number'] = value.strip()
        elif key == 'email':
            poc['poc_email'] = value.strip()
    return poc


def is_external_agency_meta_line(line):
    label = line.partition(':')[0].strip().lower()
    return label in ('poc', 'phone', 'email')


def get_external_agency_visible_notes(notes):
    lines = []
    for line in (notes or '').splitlines():
        if line.startswith(MONTHLY_EXTERNAL_ASSIGNMENT_PREFIX):
            continue
        if is_external_agency_meta_line(line):
            continue
        lines.append(line)
    return '\n'.join(lines).strip()


def build_external_agency_poc_notes(existing_notes, poc_name='', poc_number='', poc_email='', visible_notes=None):
    preserved_lines = []
    for line in (existing_notes or '').splitlines():
        if line.startswith(MONTHLY_EXTERNAL_ASSIGNMENT_PREFIX):
            preserved_lines.append(line)
        elif visible_notes is None and not is_external_agency_meta_line(line):
            preserved_lines.append(line)

    if visible_notes is not None:
        preserved_lines.extend(line for line in visible_notes.strip().splitlines() if line.strip())

    poc_lines = []
    if poc_name:
        poc_lines.append(f'POC: {poc_name}')
    if poc_number:
        poc_lines.append(f'Phone: {poc_number}')
    if poc_email:
        poc_lines.append(f'Email: {poc_email}')
    return '\n'.join([*preserved_lines, *poc_lines]).strip()


def serialize_monthly_flow(flow):
    display_label = (flow.wave_plan or DEFAULT_MONTHLY_WAVE_PLAN) if flow.node_type == MonthlyFlightFlow.FLIGHT_WINDOW else flow.display_name
    if not current_unit().flies_aircraft and flow.node_type == MonthlyFlightFlow.CUSTOM and flow.notes:
        display_label = f'{display_label}\n{flow.notes}'
    return {
        'id': flow.id,
        'source': 'monthly',
        'title': flow.display_name,
        'node_type': flow.node_type,
        'category_id': flow.category_id or '',
        'category_name': flow.category.name if flow.category else '',
        'flow_date': flow.flow_date.isoformat(),
        'start_label': flow.start_time.strftime('%H%M'),
        'end_label': flow.end_time.strftime('%H%M'),
        'duration_minutes': flow.duration_minutes,
        'duration_label': flow.duration_label,
        'wave_plan': display_label if flow.node_type == MonthlyFlightFlow.FLIGHT_WINDOW else '',
        'poc_name': flow.poc_name,
        'poc_phone': flow.poc_phone,
        'poc_email': flow.poc_email,
        'display_label': display_label,
        'notes': flow.notes,
        'color': flow.color or '#d9d9d9',
        'is_recurring': flow.is_recurring,
        'recurrence_start_date': flow.recurrence_start_date.isoformat() if flow.recurrence_start_date else '',
        'recurrence_end_date': flow.recurrence_end_date.isoformat() if flow.recurrence_end_date else '',
        'recurrence_group_key': flow.recurrence_group_key,
        'edit_url': f'{reverse("events:month-flows")}?month={flow.month.strftime("%Y-%m")}&flow={flow.id}',
        'delete_url': reverse('events:month-flow-delete', args=[flow.id]),
    }


def sync_recurring_monthly_flows(flow, user=None):
    if flow.node_type != MonthlyFlightFlow.EVENT or not flow.is_recurring:
        return [flow]
    if not flow.recurrence_start_date or not flow.recurrence_end_date:
        return [flow]
    if flow.recurrence_end_date < flow.recurrence_start_date:
        return [flow]

    if not flow.recurrence_group_key:
        flow.recurrence_group_key = str(uuid.uuid4())
        flow.save(update_fields=['recurrence_group_key', 'updated_at'])

    desired_dates = []
    current_date = flow.recurrence_start_date
    while current_date <= flow.recurrence_end_date:
        desired_dates.append(current_date)
        current_date += timedelta(days=1)

    MonthlyFlightFlow.objects.filter(
        recurrence_group_key=flow.recurrence_group_key,
    ).exclude(
        flow_date__in=desired_dates,
    ).delete()

    synced = [flow]
    for flow_date in desired_dates:
        if flow_date == flow.flow_date:
            continue
        sibling = MonthlyFlightFlow.objects.filter(
            recurrence_group_key=flow.recurrence_group_key,
            flow_date=flow_date,
        ).first()
        if not sibling:
            sibling = MonthlyFlightFlow(
                recurrence_group_key=flow.recurrence_group_key,
                flow_date=flow_date,
                month=flow_date.replace(day=1),
                node_type=flow.node_type,
                created_by=user if getattr(user, 'is_authenticated', False) else flow.created_by,
            )
        sibling.title = flow.title
        sibling.start_time = flow.start_time
        sibling.duration_minutes = flow.duration_minutes
        sibling.wave_plan = ''
        sibling.notes = flow.notes
        sibling.color = flow.color
        sibling.is_recurring = True
        sibling.recurrence_start_date = flow.recurrence_start_date
        sibling.recurrence_end_date = flow.recurrence_end_date
        sibling.external_agency = None
        sibling.order = flow.order
        sibling.month = flow_date.replace(day=1)
        sibling.save()
        synced.append(sibling)

    return sorted(synced, key=lambda item: (item.flow_date, item.start_time, item.order))


def clear_recurring_monthly_flows(flow, recurrence_group_key=''):
    group_key = recurrence_group_key or flow.recurrence_group_key
    if group_key:
        MonthlyFlightFlow.objects.filter(recurrence_group_key=group_key).exclude(pk=flow.pk).delete()
    if flow.recurrence_group_key:
        flow.recurrence_group_key = ''
        flow.save(update_fields=['recurrence_group_key', 'updated_at'])
    return [flow]


def serialize_weekly_external_assignment_for_month(assignment):
    poc = parse_external_agency_poc(assignment.notes)
    visible_notes = get_external_agency_visible_notes(assignment.notes)
    return {
        'id': assignment.id,
        'source': 'weekly',
        'title': assignment.external_agency.name if assignment.external_agency else assignment.display_title,
        'node_type': MonthlyFlightFlow.EXTERNAL_AGENCY,
        'flow_date': assignment.schedule_date.isoformat(),
        'start_label': assignment.start_time.strftime('%H%M'),
        'end_label': assignment.end_time.strftime('%H%M'),
        'start_value': assignment.start_time.strftime('%H:%M'),
        'end_value': assignment.end_time.strftime('%H:%M'),
        'duration_label': '',
        'wave_plan': assignment.external_agency.name if assignment.external_agency else assignment.display_title,
        'display_label': assignment.external_agency.name if assignment.external_agency else assignment.display_title,
        'notes': visible_notes,
        'color': assignment.external_status.color if assignment.external_status else '#6c757d',
        'external_agency_id': assignment.external_agency_id or '',
        'external_agency_shop': assignment.external_agency.shop if assignment.external_agency else '',
        'external_status_id': assignment.external_status_id or '',
        'external_poc_name': poc['poc_name'],
        'external_poc_number': poc['poc_number'],
        'external_poc_email': poc['poc_email'],
        'edit_url': f'{reverse("events:home")}?week={assignment.schedule_date.isoformat()}',
        'delete_url': reverse('events:schedule-delete-node'),
    }


def add_months(date_value, offset):
    month_index = (date_value.year * 12) + date_value.month - 1 + offset
    year = month_index // 12
    month = (month_index % 12) + 1
    return date_value.replace(year=year, month=month, day=1)


def build_month_schedule(month_start):
    month_calendar = calendar.Calendar(firstweekday=0)
    weeks = month_calendar.monthdatescalendar(month_start.year, month_start.month)
    first_day = weeks[0][0]
    last_day = weeks[-1][-1]
    availability_by_date = build_monthly_day_availability(first_day, last_day) if current_unit().flies_aircraft else {}
    flows_by_date = {}
    exercise_markers_by_date = build_monthly_exercise_markers_by_date(first_day, last_day) if current_unit().flies_aircraft else {}
    flows = MonthlyFlightFlow.objects.filter(month=month_start).exclude(node_type=MonthlyFlightFlow.EXERCISE)
    if not current_unit().flies_aircraft:
        flows = flows.filter(node_type=MonthlyFlightFlow.CUSTOM, category__name__in=[label for _, label in SUPPORT_SCHEDULE_LANES])
    for flow in flows.order_by('flow_date', 'start_time', 'order'):
        if (
            flow.node_type == MonthlyFlightFlow.EXTERNAL_AGENCY
            and ScheduleAssignment.objects.filter(
                schedule_date=flow.flow_date,
                notes__contains=f'{MONTHLY_EXTERNAL_ASSIGNMENT_PREFIX}{flow.id}',
            ).exists()
        ):
            continue
        flows_by_date.setdefault(flow.flow_date, []).append(serialize_monthly_flow(flow))
    for assignment in ScheduleAssignment.objects.select_related('external_agency', 'external_status').filter(
        schedule_date__gte=first_day,
        schedule_date__lte=last_day,
        external_agency__isnull=False,
    ).order_by('schedule_date', 'start_time'):
        if current_unit().flies_aircraft:
            flows_by_date.setdefault(assignment.schedule_date, []).append(serialize_weekly_external_assignment_for_month(assignment))

    return [
        [
            {
                'date': day,
                'day_number': day.day,
                'is_current_month': day.month == month_start.month,
                'is_today': day == timezone.localdate(),
                'url': f'{reverse("events:home")}?week={day.isoformat()}',
                'flows': flows_by_date.get(day, []),
                'exercise_markers': exercise_markers_by_date.get(day, []),
                'aircraft_availability': availability_by_date.get(day, {}),
            }
            for day in week
        ]
        for week in weeks
    ]


def build_monthly_day_availability(first_day, last_day):
    today = timezone.localdate()
    if last_day >= today:
        ensure_maintenance_status_board_for_date(today)

    active_aircraft_ids = set(MaintenanceAircraft.objects.filter(is_active=True).values_list('id', flat=True))
    status_start = min(first_day, today) if last_day >= today else first_day
    statuses_by_date = {}
    for board_date, aircraft_id, state in MaintenanceAircraftDailyStatus.objects.filter(
        board_date__gte=status_start,
        board_date__lte=last_day,
        aircraft__isnull=False,
    ).values_list('board_date', 'aircraft_id', 'state'):
        if board_date >= today and aircraft_id not in active_aircraft_ids:
            continue
        statuses_by_date.setdefault(board_date, {})[aircraft_id] = state

    readiness_by_date = {}
    for node in MaintenancePlanNode.objects.filter(
        plan_date__gte=status_start,
        plan_date__lte=last_day,
        template__isnull=True,
        code__isnull=True,
        aircraft__isnull=False,
    ).order_by('plan_date', 'start_time', 'id'):
        if node.plan_date >= today and node.aircraft_id not in active_aircraft_ids:
            continue
        if is_maintenance_readiness_node(node):
            state = get_maintenance_readiness_state(node)
            if state:
                readiness_by_date.setdefault(node.plan_date, []).append((node.aircraft_id, state))

    demand_events_by_date = {}
    flight_flows = MonthlyFlightFlow.objects.filter(
        node_type=MonthlyFlightFlow.FLIGHT_WINDOW,
        flow_date__gte=first_day - timedelta(days=1),
        flow_date__lte=last_day,
    )
    for flow in flight_flows:
        for spec in build_monthly_flow_flight_specs(flow):
            current_day = max(first_day, spec['start_dt'].date())
            final_day = min(last_day, (spec['end_dt'] - timedelta(microseconds=1)).date())
            while current_day <= final_day:
                day_start = datetime.combine(current_day, time.min)
                day_end = day_start + timedelta(days=1)
                events = demand_events_by_date.setdefault(current_day, [])
                events.append((max(spec['start_dt'], day_start), 1))
                events.append((min(spec['end_dt'], day_end), -1))
                current_day += timedelta(days=1)

    required_by_date = {}
    for day, events in demand_events_by_date.items():
        in_flight = peak = 0
        for _when, change in sorted(events):
            in_flight += change
            peak = max(peak, in_flight)
        required_by_date[day] = peak

    states = {}
    availability = {}
    event_days = set(statuses_by_date) | set(readiness_by_date)
    event_days.update(first_day + timedelta(days=offset) for offset in range((last_day - first_day).days + 1))
    for day in sorted(event_days):
        if day < today:
            day_states = statuses_by_date.get(day, {}).copy()
        else:
            states.update(statuses_by_date.get(day, {}))
            day_states = states
        for aircraft_id, state in readiness_by_date.get(day, []):
            day_states[aircraft_id] = state
        if first_day <= day <= last_day:
            tally = build_maintenance_aircraft_tally_from_states(day_states.values())
            required = required_by_date.get(day, 0)
            availability[day] = {
                'pmc': tally['pmc'],
                'fmc': tally['fmc'],
                'down': tally['down'],
                'flyable': tally['flyable'],
                'required': required,
                'shortage': required > tally['flyable'],
            }
    return availability


def build_monthly_exercise_calendar_nodes(month_start):
    month_end = add_months(month_start, 1) - timedelta(days=1)
    return [
        serialize_monthly_exercise_marker(flow)
        for flow in MonthlyFlightFlow.objects.filter(
            node_type=MonthlyFlightFlow.EXERCISE,
            recurrence_start_date__lte=month_end,
            recurrence_end_date__gte=month_start,
        ).order_by('recurrence_start_date', 'title')
    ]


def build_monthly_exercise_markers_by_date(first_day, last_day):
    markers_by_date = {}
    exercises = MonthlyFlightFlow.objects.filter(
        node_type=MonthlyFlightFlow.EXERCISE,
        recurrence_start_date__lte=last_day,
        recurrence_end_date__gte=first_day,
    ).order_by('recurrence_start_date', 'title')
    for exercise in exercises:
        current_date = max(first_day, exercise.recurrence_start_date or exercise.flow_date)
        end_date = min(last_day, exercise.recurrence_end_date or exercise.flow_date)
        while current_date <= end_date:
            markers_by_date.setdefault(current_date, []).append(serialize_monthly_exercise_marker(exercise))
            current_date += timedelta(days=1)
    return markers_by_date


def serialize_monthly_exercise_marker(flow):
    start_date = flow.recurrence_start_date or flow.flow_date
    end_date = flow.recurrence_end_date or flow.flow_date
    return {
        'id': flow.id,
        'title': flow.title,
        'color': flow.color or '#f0c04c',
        'start_date': start_date,
        'end_date': end_date,
        'date_label': f'{start_date.strftime("%d %b")} - {end_date.strftime("%d %b")}',
        'edit_url': f'{reverse("events:month-flows")}?month={flow.month.strftime("%Y-%m")}&type={MonthlyFlightFlow.EXERCISE}&flow={flow.id}',
    }


def build_monthly_node_category_sections():
    categories = MonthlyNodeCategory.objects.all()
    if not current_unit().flies_aircraft:
        categories = categories.filter(name__in=[label for _, label in SUPPORT_SCHEDULE_LANES])
    categories = list(categories.order_by('name'))
    for category in categories:
        category.active_presets = list(
            MonthlyFlowPreset.objects.filter(
                is_active=True,
                node_type=MonthlyFlowPreset.CUSTOM,
                category=category,
            ).order_by('start_time', 'title')
        )
    return categories


def get_assignments_for_schedule_date(selected_date):
    previous_date = selected_date - timedelta(days=1)
    assignments = list(ScheduleAssignment.objects.select_related(
        'pilot__qualification',
        'secondary_pilot__qualification',
        'code',
        'code__flight_clearance',
        'scl_configuration',
        'simulator_spins',
        'simulator_console_operator',
        'airspace_subselection',
        'external_agency',
        'external_status',
    ).prefetch_related(
        'airspace_subselections',
        'additional_codes',
        'additional_scl_configurations',
    ).filter(
        schedule_date__in=(previous_date, selected_date),
    ))
    return [
        assignment
        for assignment in assignments
        if assignment.schedule_date == selected_date
        or is_previous_day_duty_visible_on_date(assignment, selected_date)
    ]


def is_previous_day_duty_visible_on_date(assignment, selected_date):
    if assignment.schedule_date >= selected_date:
        return False
    if not (assignment.code and assignment.code.code_type == ScheduleCode.DUTY):
        return False
    start_dt, end_dt = get_assignment_datetimes(assignment)
    day_start = datetime.combine(selected_date, time(SCHEDULE_START_HOUR, 0))
    day_end = datetime.combine(selected_date + timedelta(days=1), time(0, 0))
    return end_dt > day_start and start_dt < day_end


def build_week_schedule(selected_date, user=None):
    week_start = selected_date - timedelta(days=selected_date.weekday())
    week_end = week_start + timedelta(days=6)
    timeline = build_timeline()

    week_days = []
    for offset in range(7):
        current_date = week_start + timedelta(days=offset)
        week_days.append({
            'date': current_date,
            'iso': current_date.isoformat(),
            'label': current_date.strftime('%a'),
            'short_date': current_date.strftime('%d %b'),
            'active': current_date == selected_date,
            'url': f'{reverse("events:home")}?week={current_date.isoformat()}',
        })

    pilots = list(Pilot.objects.select_related('qualification').filter(is_active=True))
    schedule_codes = list(ScheduleCode.objects.filter(is_active=True))
    assignments = get_assignments_for_schedule_date(selected_date)
    if not current_unit().flies_aircraft:
        assignments = [assignment for assignment in assignments if is_note_assignment(assignment)]
    created_recurring_assignments = []
    synced_monthly_flow_assignments = []
    if current_unit().flies_aircraft:
        created_recurring_assignments = ensure_recurring_planned_flow_assignments(selected_date, schedule_codes, assignments, user)
        synced_monthly_flow_assignments = sync_monthly_flow_flight_assignments(selected_date, user)
    if created_recurring_assignments or synced_monthly_flow_assignments:
        assignments = get_assignments_for_schedule_date(selected_date)
    meetings = DefaultMeeting.objects.filter(is_active=True)
    used_airports = get_used_flight_airports(assignments)
    flight_airports = FlightAirportLocation.objects.filter(is_active=True) if FlightAirportLocation else []

    daily_pilot_totals = build_daily_pilot_totals(assignments)
    pilot_summaries = [
        {
            'pilot': pilot,
            'is_current': pilot.is_current_for(selected_date),
            'event_count': daily_pilot_totals.get(pilot.id, {}).get('event_count', 0),
        }
        for pilot in pilots
    ]
    maintenance_readiness_nodes = get_maintenance_readiness_nodes_for_date(selected_date) if current_unit().flies_aircraft else []
    maintenance_readiness_items = build_maintenance_readiness_schedule_items(
        selected_date,
        timeline,
        maintenance_readiness_nodes,
    )
    day_lanes = build_day_lanes(
        selected_date,
        timeline,
        assignments,
        meetings,
        maintenance_readiness_items=maintenance_readiness_items,
    )
    s3_lane_keys = set(S3_DASHBOARD_LANES)
    non_s3_day_lanes = [lane for lane in day_lanes if lane['key'] not in s3_lane_keys]
    s_shop_node_menus = build_s_shop_node_menus()
    if not current_unit().flies_aircraft:
        s_shop_node_menus = [
            {'name': label, 'lane': key, 'icon': 'fas fa-sticky-note'}
            for key, label in SUPPORT_SCHEDULE_LANES
        ]
    monthly_flow_windows = build_monthly_flow_windows(selected_date, timeline)
    monthly_event_nodes = build_monthly_event_nodes(selected_date, timeline)
    flight_weather_rows = build_flight_weather_rows(selected_date, used_airports)
    selected_day_label = selected_date.strftime('%A, %b %d, %Y')
    valid_pilots_count = sum(1 for item in pilot_summaries if item['is_current'])

    return {
        'week_days': week_days,
        'week_start': week_start,
        'week_end': week_end,
        'selected_date': selected_date,
        'selected_date_iso': selected_date.isoformat(),
        'selected_day_label': selected_day_label,
        'previous_week': (week_start - timedelta(days=7)).isoformat(),
        'next_week': (week_start + timedelta(days=7)).isoformat(),
        'current_week': week_start.isoformat(),
        'timeline': timeline,
        'timeline_count': len(timeline),
        'timeline_width': len(timeline) * DEFAULT_SCHEDULE_SLOT_WIDTH,
        'maintenance_aircraft_tally': get_maintenance_aircraft_tally(selected_date) if current_unit().flies_aircraft else {},
        'maintenance_projected_aircraft_tally': get_projected_maintenance_aircraft_tally(
            selected_date,
            maintenance_readiness_nodes,
        ) if current_unit().flies_aircraft else {},
        's3_schedule_lanes': [lane for lane in day_lanes if lane['key'] in s3_lane_keys],
        'schedule_lanes': non_s3_day_lanes,
        'weekly_note_templates': ScheduleCode.objects.filter(code_type=ScheduleCode.NOTE, is_active=True),
        'pre_s3_schedule_lanes': [
            lane for lane in non_s3_day_lanes
            if lane['key'] in (ScheduleAssignment.ROSTER, S_SHOP_DASHBOARD_LANES['S-2'])
        ],
        'post_s3_schedule_lanes': [
            lane for lane in non_s3_day_lanes
            if lane['key'] not in (ScheduleAssignment.ROSTER, S_SHOP_DASHBOARD_LANES['S-2'])
        ],
        'monthly_flow_windows': monthly_flow_windows,
        'monthly_event_nodes': monthly_event_nodes,
        'flight_weather_rows': flight_weather_rows,
        'pilots': pilots,
        'pilot_summaries': pilot_summaries,
        's_shop_node_menus': s_shop_node_menus,
        'pre_s3_node_menus': [shop for shop in s_shop_node_menus if shop['name'] in ('S-1', 'S-2')],
        'post_s3_node_menus': [shop for shop in s_shop_node_menus if shop['name'] in ('S-4', 'S-5', 'S-6')],
        'event_codes': [code for code in schedule_codes if code.code_type == ScheduleCode.EVENT],
        'flight_scl_configurations': SCLConfiguration.objects.filter(is_active=True),
        'simulator_spins_options': SimulatorSpins.objects.filter(is_active=True),
        'simulator_codes': [code for code in schedule_codes if code.code_type == ScheduleCode.SIMULATOR],
        'airspace_codes': [code for code in schedule_codes if code.code_type == ScheduleCode.AIRSPACE],
        'duty_codes': [code for code in schedule_codes if code.code_type == ScheduleCode.DUTY],
        'sniv_codes': [code for code in schedule_codes if code.code_type == ScheduleCode.SNIV],
        'mx_codes': [code for code in schedule_codes if code.code_type == ScheduleCode.MX],
        's4_codes': [code for code in schedule_codes if code.code_type == ScheduleCode.S4],
        'airspace_subselections': AirspaceSubSelection.objects.filter(is_active=True, airspace__is_active=True).select_related('airspace'),
        'flight_airports': flight_airports,
        'sun_events': build_sun_events_for_airport_codes(selected_date, used_airports),
        'external_agencies': get_external_agencies_for_shop(ExternalAgency.SHOP_S3),
        's3_external_agencies': get_external_agencies_for_shop(ExternalAgency.SHOP_S3),
        's4_external_agencies': get_external_agencies_for_shop(ExternalAgency.SHOP_S4),
        'external_statuses': get_external_agency_statuses(),
        'schedule_codes': schedule_codes,
        'meeting_people': build_meeting_person_options(),
        'currency_rule_count': CurrencyRule.objects.filter(is_active=True).count() + CurrencyPolicy.objects.filter(is_active=True).count(),
        'default_meetings': meetings,
        'all_currency_valid': bool(pilot_summaries) and valid_pilots_count == len(pilot_summaries),
        'valid_pilots_count': valid_pilots_count,
    }


def get_assignments_for_week(week_start, week_end):
    return list(ScheduleAssignment.objects.select_related(
        'pilot__qualification',
        'secondary_pilot__qualification',
        'code',
        'external_agency',
    ).prefetch_related('additional_codes').filter(
        schedule_date__gte=week_start,
        schedule_date__lte=week_end,
    ))


def build_daily_pilot_totals(assignments):
    totals = {}
    for assignment in assignments:
        pilot_ids = get_assignment_pilot_ids(assignment)
        if not pilot_ids:
            continue

        for pilot_id in pilot_ids:
            total = totals.setdefault(pilot_id, {
                'event_count': 0,
            })
            total['event_count'] += 1

    return {
        pilot_id: {
            'event_count': total['event_count'],
        }
        for pilot_id, total in totals.items()
    }


def build_meeting_person_options():
    options = []
    seen_names = set()
    seen_keys = set()

    def add_option(key, name, source, detail=''):
        clean_name = clean_meeting_person_name(name)
        if not clean_name:
            return
        normalized_name = normalize_meeting_person_name(clean_name)
        if key in seen_keys or normalized_name in seen_names:
            return
        seen_keys.add(key)
        seen_names.add(normalized_name)
        label_parts = [source]
        if detail:
            label_parts.append(detail)
        options.append({
            'key': key,
            'name': clean_name,
            'label': f'{clean_name} - {" | ".join(label_parts)}',
        })

    for pilot in Pilot.objects.select_related('qualification').filter(is_active=True).order_by('name'):
        qualification = pilot.get_qualification_display() if pilot.qualification else ''
        add_option(f'pilot:{pilot.id}', pilot.name, 'Pilot Roster', qualification)

    personnel = Personnel.objects.filter(is_active=True).select_related(
        'category',
        'subcategory',
        'qualification',
        'pilot',
    ).order_by('category__order', 'subcategory__order', 'order', 'name')
    for person in personnel:
        key = f'pilot:{person.pilot_id}' if person.pilot_id else f'personnel:{person.id}'
        details = []
        if person.category:
            details.append(person.category.name)
        if person.subcategory:
            details.append(person.subcategory.name)
        if person.qualification:
            details.append(person.qualification.name)
        add_option(key, person.name, 'Master Roster', ' / '.join(details))

    return options


def clean_meeting_person_name(value):
    return ' '.join(str(value or '').strip().split())


def normalize_meeting_person_name(value):
    return re.sub(r'[^a-z0-9]+', ' ', clean_meeting_person_name(value).casefold()).strip()


def build_meeting_person_lookup():
    lookup = {}
    for option in build_meeting_person_options():
        normalized_name = normalize_meeting_person_name(option['name'])
        if normalized_name:
            lookup[normalized_name] = {
                'key': option['key'],
                'name': option['name'],
            }
    return lookup


def get_meeting_people_for_conflicts(attendees='', poc='', people_lookup=None):
    people_lookup = people_lookup or build_meeting_person_lookup()
    selected = {}
    for value in (attendees, poc):
        normalized_text = f' {normalize_meeting_person_name(value)} '
        if not normalized_text.strip():
            continue
        for token in re.split(r'[\r\n;]+', str(value or '')):
            person = people_lookup.get(normalize_meeting_person_name(token))
            if person:
                selected[person['key']] = person
        for normalized_name, person in people_lookup.items():
            if normalized_name and f' {normalized_name} ' in normalized_text:
                selected[person['key']] = person
    return selected.values()


def get_meeting_datetimes(selected_date, start_time, end_time):
    start_dt = datetime.combine(selected_date, start_time)
    end_dt = datetime.combine(selected_date, end_time)
    if end_dt <= start_dt:
        end_dt += timedelta(days=1)
    return start_dt, end_dt


def get_used_flight_airports(assignments):
    return sorted({
        airport
        for assignment in assignments
        if assignment.lane == ScheduleAssignment.FLIGHTS
        for airport in (assignment.departure_airport, assignment.arrival_airport)
        if airport
    })


def build_current_sun_events(selected_date):
    assignments = get_assignments_for_schedule_date(selected_date)
    used_airports = get_used_flight_airports(assignments)
    return build_sun_events_for_airport_codes(selected_date, used_airports, allow_coordinate_lookup=True)


def build_actual_flight_summary(week_start, week_end, assignments):
    edits = {
        (edit.schedule_date, edit.row_key, edit.field_name): edit.value
        for edit in WorkingFlightScheduleCell.objects.filter(
            schedule_date__gte=week_start,
            schedule_date__lte=week_end,
            section=WorkingFlightScheduleCell.FLIGHTS,
            field_name__in=('taxi', 'land'),
        )
    }
    assignments_by_date = {}
    for assignment in assignments:
        if is_flight_event_assignment(assignment):
            assignments_by_date.setdefault(assignment.schedule_date, []).append(assignment)

    pilot_totals = {}
    total_minutes = 0
    total_events = 0
    current_date = week_start
    while current_date <= week_end:
        for entry in build_working_flight_row_entries(assignments_by_date.get(current_date, [])):
            assignment = entry['assignment']
            row_key = get_working_flight_assignment_row_key(assignment)
            duration_minutes = actual_flight_duration_minutes(
                edits.get((current_date, row_key, 'taxi'), ''),
                edits.get((current_date, row_key, 'land'), ''),
            )
            if duration_minutes is None:
                continue

            total_minutes += duration_minutes
            total_events += 1
            pilot_ids = get_assignment_pilot_ids(assignment)
            for pilot_id in pilot_ids:
                pilot_total = pilot_totals.setdefault(pilot_id, {
                    'actual_flight_minutes': 0,
                    'actual_flight_events': 0,
                })
                pilot_total['actual_flight_minutes'] += duration_minutes
                pilot_total['actual_flight_events'] += 1
        current_date += timedelta(days=1)

    return {
        'pilots': pilot_totals,
        'actual_flight_minutes': total_minutes,
        'actual_flight_events': total_events,
    }


def build_weekly_pilot_summaries(pilots, assignments, actual_flight_totals=None):
    actual_flight_totals = actual_flight_totals or {}
    totals = {
        pilot.id: {
            'flight_minutes': 0,
            'flight_events': 0,
            'simulator_events': 0,
            'duty_minutes': 0,
        }
        for pilot in pilots
    }

    for assignment in assignments:
        pilot_ids = get_assignment_pilot_ids(assignment)
        if not pilot_ids:
            continue

        duration_minutes = get_assignment_duration_minutes(assignment)
        for pilot_id in pilot_ids:
            if pilot_id not in totals:
                continue
            if is_flight_event_assignment(assignment):
                totals[pilot_id]['flight_minutes'] += duration_minutes
                totals[pilot_id]['flight_events'] += 1
            elif is_simulator_event_assignment(assignment):
                totals[pilot_id]['simulator_events'] += 1
            elif is_stood_duty_assignment(assignment):
                totals[pilot_id]['duty_minutes'] += duration_minutes

    return [
        {
            'pilot': pilot,
            'flight_hours': format_hours_short(totals[pilot.id]['flight_minutes']),
            'flight_events': totals[pilot.id]['flight_events'],
            'simulator_events': totals[pilot.id]['simulator_events'],
            'duty_hours': format_hours_short(totals[pilot.id]['duty_minutes']),
            'actual_flight_hours': format_hours_short(
                actual_flight_totals.get(pilot.id, {}).get('actual_flight_minutes', 0)
            ),
            'actual_flight_events': actual_flight_totals.get(pilot.id, {}).get('actual_flight_events', 0),
        }
        for pilot in pilots
    ]


def build_weekly_schedule_summary(assignments, actual_flight_summary=None):
    actual_flight_summary = actual_flight_summary or {}
    flight_minutes = 0
    flight_events = 0
    simulator_events = 0
    duty_minutes = 0

    for assignment in assignments:
        duration_minutes = get_assignment_duration_minutes(assignment)
        if is_flight_event_assignment(assignment):
            flight_events += 1
            flight_minutes += duration_minutes
        elif is_simulator_event_assignment(assignment):
            simulator_events += 1
        elif is_stood_duty_assignment(assignment):
            duty_minutes += duration_minutes

    return {
        'flight_hours': format_hours_short(flight_minutes),
        'flight_events': flight_events,
        'simulator_events': simulator_events,
        'duty_hours': format_hours_short(duty_minutes),
        'actual_flight_hours': format_hours_short(actual_flight_summary.get('actual_flight_minutes', 0)),
        'actual_flight_events': actual_flight_summary.get('actual_flight_events', 0),
    }


def get_assignment_pilot_ids(assignment):
    pilot_ids = []
    if assignment.pilot_id:
        pilot_ids.append(assignment.pilot_id)
    if assignment.secondary_pilot_id and assignment.secondary_pilot_id not in pilot_ids:
        pilot_ids.append(assignment.secondary_pilot_id)
    return pilot_ids


def get_assignment_duration_minutes(assignment):
    start_dt, end_dt = get_assignment_datetimes(assignment)
    return max(0, int((end_dt - start_dt).total_seconds() / 60))


def is_sniv_assignment(assignment):
    return assignment.lane == ScheduleAssignment.PLANNED_FLOW and bool(
        (assignment.title or '').upper() == 'SNIV'
        or (assignment.code and assignment.code.code_type == ScheduleCode.SNIV)
    )


def is_flight_event_assignment(assignment):
    if assignment.lane != ScheduleAssignment.FLIGHTS:
        return False
    if is_note_assignment(assignment):
        return False
    if assignment.external_agency_id:
        return False
    return not (assignment.code and assignment.code.code_type == ScheduleCode.MX)


def is_simulator_event_assignment(assignment):
    if assignment.lane != ScheduleAssignment.SIMULATOR:
        return False
    return not (assignment.code and assignment.code.code_type == ScheduleCode.MX)


def is_stood_duty_assignment(assignment):
    return (
        assignment.lane == ScheduleAssignment.PLANNED_FLOW
        and assignment.code
        and assignment.code.code_type == ScheduleCode.DUTY
        and bool(get_assignment_pilot_ids(assignment))
    )


def is_gdo_sdo_duty_assignment(assignment):
    if not is_stood_duty_assignment(assignment):
        return False
    duty_text = ' '.join(
        str(value or '')
        for value in (
            assignment.title,
            assignment.code.code if assignment.code else '',
            assignment.code.label if assignment.code else '',
        )
    ).upper()
    return any(
        re.search(rf'(?<![A-Z0-9]){re.escape(duty_code)}(?![A-Z0-9])', duty_text)
        for duty_code in NEXT_DAY_GDO_SDO_DUTY_CODES
    )


def is_gdo_sdo_next_day_restricted_assignment(assignment):
    return (
        is_flight_event_assignment(assignment)
        or is_simulator_event_assignment(assignment)
        or is_stood_duty_assignment(assignment)
    )


def format_hours_short(minutes):
    return f'{minutes / 60:.1f}h'


def build_timeline():
    slots = []
    current = datetime.combine(timezone.localdate(), time(SCHEDULE_START_HOUR, 0))
    end = datetime.combine(timezone.localdate(), time(0, 0)) + timedelta(days=1)
    index = 1

    while current < end:
        slot_time = current.time()
        slots.append({
            'index': index,
            'time': slot_time,
            'value': slot_time.strftime('%H:%M'),
            'label': slot_time.strftime('%H%M'),
            'zulu_label': (current - timedelta(hours=9)).time().strftime('%H%MZ'),
        })
        index += 1
        current += timedelta(minutes=SLOT_MINUTES)

    return slots


def parse_monthly_flow_wave_plan(wave_plan):
    text = (wave_plan or DEFAULT_MONTHLY_WAVE_PLAN).strip()
    text = re.sub(r'(?i)hot\s*seat', ' HS ', text)
    text = re.sub(r'(?i)\bpit\b', ' P ', text)
    tokens = re.findall(r'\d+|HS|P', text.upper())
    waves = []
    gaps = []
    expecting_gap = False
    for token in tokens:
        if token.isdigit():
            count = max(1, int(token))
            waves.append({'aircraft_count': count, 'gap_after': ''})
            expecting_gap = True
        elif token in ('P', 'HS') and expecting_gap and waves:
            gaps.append(token)
            expecting_gap = False

    if not waves:
        return []

    for index, gap in enumerate(gaps[:max(0, len(waves) - 1)]):
        waves[index]['gap_after'] = gap
    return waves


def get_monthly_flow_gap_minutes(gap_code, current_aircraft_count=0, next_aircraft_count=0):
    if gap_code == 'P':
        return 60
    if gap_code == 'HS':
        largest_wave = max(current_aircraft_count or 0, next_aircraft_count or 0)
        return 90 if largest_wave <= 2 else 120
    return 0


def build_monthly_flow_flight_specs(flow):
    waves = parse_monthly_flow_wave_plan(flow.wave_plan)
    if not waves:
        return []

    specs = []
    wave_minutes = max(SLOT_MINUTES, int(flow.duration_minutes or 0))
    current_start = datetime.combine(flow.flow_date, flow.start_time)
    for wave_index, wave in enumerate(waves, start=1):
        current_end = current_start + timedelta(minutes=wave_minutes)
        for aircraft_index in range(1, wave['aircraft_count'] + 1):
            marker = build_monthly_flow_assignment_marker(flow.id, wave_index, aircraft_index)
            specs.append({
                'marker': marker,
                'flow': flow,
                'wave_index': wave_index,
                'aircraft_index': aircraft_index,
                'start_dt': current_start,
                'end_dt': current_end,
                'start_time': current_start.time(),
                'end_time': current_end.time(),
                'vertical_row': aircraft_index + 1,
            })
        next_wave = waves[wave_index] if wave_index < len(waves) else None
        current_start = current_end + timedelta(minutes=get_monthly_flow_gap_minutes(
            wave.get('gap_after'),
            wave.get('aircraft_count', 0),
            next_wave.get('aircraft_count', 0) if next_wave else 0,
        ))
    return specs


def get_monthly_flow_total_datetimes(flow):
    specs = build_monthly_flow_flight_specs(flow)
    if not specs:
        start_dt = datetime.combine(flow.flow_date, flow.start_time)
        return start_dt, start_dt + timedelta(minutes=max(SLOT_MINUTES, flow.duration_minutes or SLOT_MINUTES))
    return specs[0]['start_dt'], max(spec['end_dt'] for spec in specs)


def build_monthly_flow_assignment_marker(flow_id, wave_index, aircraft_index):
    return f'{MONTHLY_FLOW_ASSIGNMENT_PREFIX}{flow_id}:{wave_index}:{aircraft_index}'


def get_monthly_flow_assignment_marker(notes):
    for line in (notes or '').splitlines():
        marker = line.strip()
        if marker.startswith(MONTHLY_FLOW_ASSIGNMENT_PREFIX):
            return marker
    return ''


def get_monthly_flow_id_from_assignment_marker(marker):
    if not marker.startswith(MONTHLY_FLOW_ASSIGNMENT_PREFIX):
        return None
    raw_parts = marker[len(MONTHLY_FLOW_ASSIGNMENT_PREFIX):].split(':')
    if not raw_parts or not raw_parts[0].isdigit():
        return None
    return int(raw_parts[0])


def build_monthly_flow_assignment_notes(marker, flow_notes=''):
    return '\n'.join(part for part in (marker, (flow_notes or '').strip()) if part)


@transaction.atomic
def sync_monthly_flow_flight_assignments(selected_date, user=None):
    flows = list(MonthlyFlightFlow.objects.select_for_update().filter(
        month=selected_date.replace(day=1),
        flow_date=selected_date,
        node_type=MonthlyFlightFlow.FLIGHT_WINDOW,
    ).order_by('start_time', 'order'))
    existing_assignments = list(ScheduleAssignment.objects.select_related(
        'pilot',
        'secondary_pilot',
        'code',
        'external_agency',
    ).filter(
        schedule_date=selected_date,
        lane=ScheduleAssignment.FLIGHTS,
        notes__contains=MONTHLY_FLOW_ASSIGNMENT_PREFIX,
    ))
    existing_markers = set()
    for assignment in existing_assignments:
        marker = get_monthly_flow_assignment_marker(assignment.notes)
        if marker:
            existing_markers.add(marker)

    changed = False
    date_key = selected_date.isoformat()
    for flow in flows:
        generated = set(flow.weekly_generated_slots.get(date_key, []))
        for spec in build_monthly_flow_flight_specs(flow):
            marker = spec['marker']
            if marker in generated:
                continue
            generated.add(marker)
            if marker in existing_markers:
                continue

            ScheduleAssignment.objects.create(
                schedule_date=selected_date,
                lane=ScheduleAssignment.FLIGHTS,
                start_time=spec['start_time'],
                end_time=spec['end_time'],
                vertical_row=spec['vertical_row'],
                title='Flight',
                notes=build_monthly_flow_assignment_notes(marker, flow.notes),
                created_by=user if getattr(user, 'is_authenticated', False) else None,
            )
            changed = True
        # Remember slots independently of their nodes so weekly deletions stay deleted.
        slots = sorted(generated)
        if slots != flow.weekly_generated_slots.get(date_key, []):
            flow.weekly_generated_slots[date_key] = slots
            flow.save(update_fields=['weekly_generated_slots'])

    return changed


def build_monthly_flow_windows(selected_date, timeline):
    month_start = selected_date.replace(day=1)
    windows = []
    for flow in MonthlyFlightFlow.objects.filter(
        month=month_start,
        flow_date=selected_date,
        node_type=MonthlyFlightFlow.FLIGHT_WINDOW,
    ).order_by('start_time', 'order'):
        flow_start, flow_end = get_monthly_flow_total_datetimes(flow)
        windows.append({
            'id': flow.id,
            'title': flow.title,
            'wave_plan': flow.wave_plan,
            'notes': flow.notes,
            'start_index': get_slot_index(flow_start.time(), timeline),
            'span': get_slot_span(flow_start.time(), flow_end.time()),
            'start_label': flow_start.strftime('%H%M'),
            'end_label': flow_end.strftime('%H%M'),
            'duration_label': flow.duration_label,
        })
    return windows


def build_monthly_event_nodes(selected_date, timeline):
    return [
        build_monthly_top_node(flow, timeline)
        for flow in MonthlyFlightFlow.objects.filter(
            node_type=MonthlyFlightFlow.EXERCISE,
            recurrence_start_date__lte=selected_date,
            recurrence_end_date__gte=selected_date,
        ).order_by('start_time', 'order')
    ]


def ensure_monthly_external_assignments(selected_date, user=None):
    flows = MonthlyFlightFlow.objects.filter(
        month=selected_date.replace(day=1),
        flow_date=selected_date,
        node_type=MonthlyFlightFlow.EXTERNAL_AGENCY,
        external_agency__isnull=False,
    ).select_related('external_agency')
    for flow in flows:
        marker = f'{MONTHLY_EXTERNAL_ASSIGNMENT_PREFIX}{flow.id}'
        if ScheduleAssignment.objects.filter(schedule_date=selected_date, notes__contains=marker).exists():
            continue
        end_time = flow.end_time
        notes = '\n'.join(part for part in (marker, flow.notes) if part)
        ScheduleAssignment.objects.create(
            schedule_date=selected_date,
            lane=ScheduleAssignment.FLIGHTS,
            start_time=flow.start_time,
            end_time=end_time,
            title=flow.title,
            notes=notes,
            external_agency=flow.external_agency,
            external_status=get_default_external_agency_status(),
            created_by=user if getattr(user, 'is_authenticated', False) else None,
        )


def build_monthly_external_items(selected_date, timeline):
    return [
        build_monthly_external_item(flow, timeline)
        for flow in MonthlyFlightFlow.objects.filter(
            month=selected_date.replace(day=1),
            flow_date=selected_date,
            node_type=MonthlyFlightFlow.EXTERNAL_AGENCY,
        ).select_related('external_agency').order_by('start_time', 'order')
    ]


def build_monthly_top_node(flow, timeline):
    if flow.node_type == MonthlyFlightFlow.EXERCISE:
        return {
            'id': flow.id,
            'title': flow.title,
            'start_index': 1,
            'span': max(1, len(timeline)),
            'start_label': '',
            'end_label': '',
            'color': flow.color or '#f0c04c',
            'edit_url': f'{reverse("events:month-flows")}?month={flow.month.strftime("%Y-%m")}&type={MonthlyFlightFlow.EXERCISE}&flow={flow.id}',
        }
    return {
        'id': flow.id,
        'title': flow.display_name,
        'start_index': get_slot_index(flow.start_time, timeline),
        'span': get_slot_span(flow.start_time, flow.end_time),
        'start_label': flow.start_time.strftime('%H%M'),
        'end_label': flow.end_time.strftime('%H%M'),
        'color': flow.color or '#f0c04c',
        'edit_url': f'{reverse("events:month-flows")}?month={flow.month.strftime("%Y-%m")}&flow={flow.id}',
    }


def build_monthly_external_item(flow, timeline):
    start_index = get_slot_index(flow.start_time, timeline)
    span = get_slot_span(flow.start_time, flow.end_time)
    title = flow.external_agency.name if flow.external_agency else flow.title
    return {
        'kind': 'monthly_node',
        'id': f'monthly-{flow.id}',
        'lane': ScheduleAssignment.FLIGHTS,
        'title': title,
        'node_line': title,
        'raw_title': title,
        'subtitle': '',
        'color': flow.color or '#6c757d',
        'start_index': start_index,
        'span': span,
        'start_label': flow.start_time.strftime('%H%M'),
        'end_label': flow.end_time.strftime('%H%M'),
        'start_value': flow.start_time.strftime('%H:%M'),
        'end_value': flow.end_time.strftime('%H:%M'),
        'pilot_id': '',
        'pilot_name': '',
        'secondary_pilot_id': '',
        'secondary_pilot_name': '',
        'is_grouped': False,
        'group_key': '',
        'group_label': '',
        'group_display': '',
        'group_order': 0,
        'vertical_row': 1,
        'group_count': 1,
        'is_overlayed': False,
        'qualification_rank': 0,
        'code_id': '',
        'code_type': '',
        'is_planned_flow': False,
        'is_sniv': False,
        'has_brief_debrief': False,
        'brief_slots': 0,
        'debrief_slots': 0,
        'airspace_subselection_id': '',
        'airspace_subselection_ids': [],
        'airspace_subselection_ids_csv': '',
        'airspace_status': '',
        'airspace_status_label': '',
        'external_agency_id': flow.external_agency_id or '',
        'external_status_id': '',
        'departure_airport': '',
        'arrival_airport': '',
        'start_weather': '',
        'end_weather': '',
        'start_weather_label': '',
        'end_weather_label': '',
        'notes': flow.notes,
        'is_compact': span <= 2,
    }


def build_sun_events(selected_date, airports):
    sun_events = []
    for airport in airports:
        icao = (airport.icao or '').upper()
        data = AIRPORT_SUN_DATA.get(icao)
        if data:
            sunrise, sunset = calculate_sunrise_sunset(selected_date, data['lat'], data['lon'])
            location_name = airport.name or data['name']
        else:
            sunrise, sunset = '--', '--'
            location_name = airport.name or icao
        sun_events.append({
            'icao': icao,
            'name': location_name,
            'sunrise': sunrise,
            'sunset': sunset,
            'sunrise_index': get_timeline_index_for_label(sunrise),
            'sunset_index': get_timeline_index_for_label(sunset),
        })
    return sun_events


def build_sun_events_for_airport_codes(selected_date, airport_codes, allow_coordinate_lookup=False):
    normalized_codes = []
    for code in airport_codes:
        normalized_code = normalize_airport(code)
        if normalized_code:
            normalized_codes.append(normalized_code)
    airport_codes = sorted(set(normalized_codes))
    if not airport_codes:
        return []

    airport_names = {}
    if FlightAirportLocation:
        for airport in FlightAirportLocation.objects.filter(is_active=True, icao__in=airport_codes):
            airport_names[airport.icao.upper()] = airport.name or airport.icao.upper()

    sun_events = []
    for icao in airport_codes:
        data = AIRPORT_SUN_DATA.get(icao)
        if data:
            sunrise, sunset = calculate_sunrise_sunset(selected_date, data['lat'], data['lon'])
            location_name = airport_names.get(icao, data['name'])
        elif allow_coordinate_lookup:
            latitude, longitude, _source = get_schedule_airport_coordinates(icao)
            if latitude is not None and longitude is not None:
                sunrise, sunset = calculate_sunrise_sunset(selected_date, latitude, longitude)
            else:
                sunrise, sunset = '--', '--'
            location_name = airport_names.get(icao, icao)
        else:
            sunrise, sunset = '--', '--'
            location_name = airport_names.get(icao, icao)
        sun_events.append({
            'icao': icao,
            'name': location_name,
            'sunrise': sunrise,
            'sunset': sunset,
            'sunrise_index': get_timeline_index_for_label(sunrise),
            'sunset_index': get_timeline_index_for_label(sunset),
        })
    return sun_events


def build_hourly_forecasts_for_assignment(assignment):
    airports = []
    if assignment.departure_airport:
        airports.append(assignment.departure_airport)
    if assignment.arrival_airport and assignment.arrival_airport not in airports:
        airports.append(assignment.arrival_airport)
    return build_hourly_forecasts_for_airports(assignment.schedule_date, airports)


def build_current_flight_weather_rows(selected_date):
    assignments = get_assignments_for_schedule_date(selected_date)
    return build_flight_weather_rows(selected_date, get_used_flight_airports(assignments))


def build_flight_weather_rows(selected_date, airport_codes):
    rows = []
    for forecast in build_hourly_forecasts_for_airports(selected_date, airport_codes):
        forecast_by_time = {
            hour.get('time'): hour
            for hour in forecast.get('hours') or []
            if hour.get('time')
        }
        fallback_hour = next(iter(forecast_by_time.values()), {})
        hours = []
        for hour_label in build_visible_hour_labels():
            hour = forecast_by_time.get(hour_label) or fallback_hour
            try:
                datetime.strptime(hour_label, '%H%M').time()
            except ValueError:
                continue
            hours.append({
                'time': hour_label,
                'index': get_timeline_index_for_label(hour_label) or 1,
                'weather': hour.get('weather') or 'Forecast',
                'icon': hour.get('weather_icon') or 'cloudy',
                'temperature_c': hour.get('temperature_c'),
                'precipitation_probability': hour.get('precipitation_probability'),
                'wind_speed_kt': hour.get('wind_speed_kt'),
                'wind_direction': hour.get('wind_direction'),
            })
        rows.append({
            'icao': forecast.get('icao') or '',
            'source': forecast.get('source') or 'Open-Meteo',
            'error': forecast.get('error') or '',
            'hours': hours,
        })
    return rows


def build_visible_hour_labels():
    current = datetime.combine(timezone.localdate(), time(SCHEDULE_START_HOUR, 0))
    end = datetime.combine(timezone.localdate(), time(0, 0)) + timedelta(days=1)
    labels = []
    while current < end:
        labels.append(current.strftime('%H%M'))
        current += timedelta(hours=1)
    return labels


def build_hourly_forecasts_for_airports(selected_date, airports):
    forecasts = []
    for airport in airports:
        airport = normalize_airport(airport)
        if not airport:
            continue
        forecast = build_hourly_forecast_for_airport(selected_date, airport)
        if forecast:
            forecasts.append(forecast)
    return forecasts


def build_hourly_forecast_for_airport(selected_date, airport):
    cache_key = (selected_date.isoformat(), airport)
    cached = HOURLY_FORECAST_CACHE.get(cache_key)
    if cached and (timezone.now() - cached['cached_at']).total_seconds() < HOURLY_FORECAST_CACHE_SECONDS:
        return cached['forecast']

    latitude, longitude, source = get_schedule_airport_coordinates(airport)
    if latitude is None or longitude is None:
        forecast = {
            'icao': airport,
            'source': 'Open-Meteo',
            'error': 'Coordinates were not available for this airport.',
            'hours': [],
        }
        HOURLY_FORECAST_CACHE[cache_key] = {'cached_at': timezone.now(), 'forecast': forecast}
        return forecast

    weather, error = fetch_hourly_forecast(latitude, longitude, selected_date)
    if error or not weather:
        forecast = {
            'icao': airport,
            'source': 'Open-Meteo',
            'coordinate_source': source,
            'error': error or 'Hourly forecast data was not available.',
            'hours': [],
        }
        HOURLY_FORECAST_CACHE[cache_key] = {'cached_at': timezone.now(), 'forecast': forecast}
        return forecast

    hourly = weather.get('hourly') or {}
    hours = []
    for time_text, temp, probability, weather_code, cloud_cover, wind_speed, wind_direction in zip(
        hourly.get('time') or [],
        hourly.get('temperature_2m') or [],
        hourly.get('precipitation_probability') or [],
        hourly.get('weather_code') or [],
        hourly.get('cloud_cover') or [],
        hourly.get('wind_speed_10m') or [],
        hourly.get('wind_direction_10m') or [],
    ):
        try:
            forecast_time = datetime.fromisoformat(time_text)
        except (TypeError, ValueError):
            continue
        hours.append({
            'time': forecast_time.strftime('%H%M'),
            'temperature_c': round(float(temp), 1) if temp is not None else None,
            'precipitation_probability': round(float(probability)) if probability is not None else None,
            'weather': get_open_meteo_weather_label(weather_code),
            'weather_icon': get_open_meteo_weather_icon(weather_code),
            'cloud_cover': round(float(cloud_cover)) if cloud_cover is not None else None,
            'wind_speed_kt': round(float(wind_speed)) if wind_speed is not None else None,
            'wind_direction': round(float(wind_direction)) if wind_direction is not None else None,
        })

    forecast = {
        'icao': airport,
        'source': 'Open-Meteo',
        'coordinate_source': source,
        'error': '',
        'hours': hours,
    }
    HOURLY_FORECAST_CACHE[cache_key] = {'cached_at': timezone.now(), 'forecast': forecast}
    return forecast


def get_schedule_airport_coordinates(airport):
    data = AIRPORT_SUN_DATA.get(airport)
    if data:
        return data['lat'], data['lon'], 'Schedule airport data'
    cached = SCHEDULE_AIRPORT_COORDINATE_CACHE.get(airport)
    if cached:
        return cached

    station, _station_error = fetch_station_info(airport)
    airfield_record, _runways = get_airfield_record(airport)
    latitude, longitude, source = get_airfield_coordinates(airfield_record, station)
    coordinates = (latitude, longitude, source)
    SCHEDULE_AIRPORT_COORDINATE_CACHE[airport] = coordinates
    return coordinates


def get_open_meteo_weather_label(code):
    try:
        code = int(code)
    except (TypeError, ValueError):
        return 'Forecast'
    labels = {
        0: 'Clear',
        1: 'Mostly Clear',
        2: 'Partly Cloudy',
        3: 'Overcast',
        45: 'Fog',
        48: 'Rime Fog',
        51: 'Light Drizzle',
        53: 'Drizzle',
        55: 'Heavy Drizzle',
        61: 'Light Rain',
        63: 'Rain',
        65: 'Heavy Rain',
        71: 'Light Snow',
        73: 'Snow',
        75: 'Heavy Snow',
        80: 'Light Showers',
        81: 'Showers',
        82: 'Heavy Showers',
        95: 'Thunderstorms',
        96: 'Thunderstorms/Hail',
        99: 'Heavy Thunderstorms/Hail',
    }
    return labels.get(code, 'Forecast')


def get_open_meteo_weather_icon(code):
    try:
        code = int(code)
    except (TypeError, ValueError):
        return 'cloudy'
    if code in (0, 1):
        return 'sun'
    if code == 2:
        return 'partly_sunny'
    if code in (45, 48):
        return 'fog'
    if code in (95, 96, 99):
        return 'thunderstorms'
    if code in (51, 53, 55, 61, 63, 65, 80, 81, 82):
        return 'rain'
    return 'cloudy'


def get_timeline_index_for_label(label):
    if not label or label == '--':
        return None
    try:
        slot_time = datetime.strptime(label, '%H%M').time()
    except ValueError:
        return None
    return get_slot_index(slot_time, build_timeline())


def calculate_sunrise_sunset(date_value, latitude, longitude):
    # NOAA-style approximation, returned in JST for planning display.
    day_of_year = date_value.timetuple().tm_yday
    lng_hour = longitude / 15
    sunrise = calculate_sun_time(day_of_year, latitude, lng_hour, True)
    sunset = calculate_sun_time(day_of_year, latitude, lng_hour, False)
    return format_jst_minutes(sunrise), format_jst_minutes(sunset)


def calculate_sun_time(day_of_year, latitude, lng_hour, is_sunrise):
    zenith = 90.833
    event_hour = 6 if is_sunrise else 18
    approximate = day_of_year + ((event_hour - lng_hour) / 24)
    mean_anomaly = (0.9856 * approximate) - 3.289
    true_longitude = mean_anomaly + (1.916 * math.sin(math.radians(mean_anomaly))) + (0.020 * math.sin(math.radians(2 * mean_anomaly))) + 282.634
    true_longitude = true_longitude % 360
    right_ascension = math.degrees(math.atan(0.91764 * math.tan(math.radians(true_longitude)))) % 360
    longitude_quadrant = math.floor(true_longitude / 90) * 90
    right_ascension_quadrant = math.floor(right_ascension / 90) * 90
    right_ascension = (right_ascension + longitude_quadrant - right_ascension_quadrant) / 15
    sin_declination = 0.39782 * math.sin(math.radians(true_longitude))
    cos_declination = math.cos(math.asin(sin_declination))
    cos_hour_angle = (
        math.cos(math.radians(zenith)) - (sin_declination * math.sin(math.radians(latitude)))
    ) / (cos_declination * math.cos(math.radians(latitude)))
    if cos_hour_angle > 1 or cos_hour_angle < -1:
        return None
    hour_angle = 360 - math.degrees(math.acos(cos_hour_angle)) if is_sunrise else math.degrees(math.acos(cos_hour_angle))
    hour_angle = hour_angle / 15
    local_mean_time = hour_angle + right_ascension - (0.06571 * approximate) - 6.622
    utc_hour = (local_mean_time - lng_hour) % 24
    return int(round(((utc_hour + 9) % 24) * 60))


def format_jst_minutes(minutes):
    if minutes is None:
        return '--'
    return f'{minutes // 60:02d}{minutes % 60:02d}'


@method_decorator(never_cache, name='dispatch')
class OtherUnitScheduleView(LoginRequiredMixin, View):
    def get(self, request):
        try:
            day = parse_date(request.GET.get('date', ''))
        except ValueError:
            day = None
        if not day:
            return JsonResponse({'error': 'Choose a valid schedule date.'}, status=400)
        source = {'vmfa-242': 'vmfa-121', 'vmfa-121': 'vmfa-242'}.get(current_unit().slug)
        if not source:
            raise Http404
        with unit_scope(source):
            # Use the same generated plans and stacking rules as the source dashboard.
            timeline = build_timeline()
            assignments = get_assignments_for_schedule_date(day)
            codes = list(ScheduleCode.objects.filter(is_active=True))
            ensure_recurring_planned_flow_assignments(day, codes, assignments, request.user)
            sync_monthly_flow_flight_assignments(day, request.user)
            assignments = get_assignments_for_schedule_date(day)
            readiness = build_maintenance_readiness_schedule_items(
                day, timeline, get_maintenance_readiness_nodes_for_date(day),
            )
            lanes = build_day_lanes(day, timeline, assignments, DefaultMeeting.objects.filter(is_active=True),
                                    maintenance_readiness_items=readiness)
            snapshot = []
            for lane in lanes:
                if lane['key'] not in S3_DASHBOARD_LANES:
                    continue
                items = []
                for item in lane['items']:
                    items.append({
                        'text': item.get('notes') if item.get('is_note') and item.get('notes') else item['node_line'],
                        'detail': item.get('subtitle', ''), 'color': item['color'],
                        'start': item['start_index'], 'span': item['span'], 'row': item['stack_row'],
                        'height': item.get('display_height_rows', 1),
                        'start_time': item['start_label'], 'end_time': item['end_label'],
                    })
                snapshot.append({'key': lane['key'], 'items': items})
            unit_name = current_unit().name
        return JsonResponse({'unit': unit_name, 'date': day.isoformat(),
                             'captured_at': timezone.now().isoformat(), 'lanes': snapshot})


def build_day_lanes(
    selected_date,
    timeline,
    assignments,
    meetings,
    monthly_external_items=None,
    roster_items=None,
    maintenance_readiness_items=None,
):
    meeting_override_ids = get_meeting_override_ids(assignments)
    assignment_items = [
        build_schedule_item(assignment, timeline, selected_date)
        for assignment in assignments
    ]
    meeting_items = [
        build_meeting_item(meeting, timeline)
        for meeting in meetings
        if meeting.applies_to(selected_date) and meeting.id not in meeting_override_ids
    ]

    lanes = []
    for lane_key, lane_label in get_schedule_lanes():
        items = [item for item in assignment_items if item['lane'] == lane_key]
        if lane_key == ScheduleAssignment.FLIGHTS and monthly_external_items:
            items.extend(monthly_external_items)
        if lane_key == ScheduleAssignment.MAINTENANCE and maintenance_readiness_items:
            items.extend(maintenance_readiness_items)
        if roster_items:
            items.extend([item for item in roster_items if item.get('lane') == lane_key])
        if lane_key == ScheduleAssignment.MEETING:
            items.extend(meeting_items)
        items = assign_stack_rows(sorted(items, key=lambda item: (*get_item_time_range(item), item['span'])))
        lanes.append({
            'key': lane_key,
            'label': lane_label,
            'items': items,
        'row_count': max([item.get('stack_row', 1) + get_item_row_span(item) - 1 for item in items] + [1]) + get_lane_extra_rows(lane_key),
            'cells': timeline,
        })
    return lanes


def get_lane_extra_rows(lane_key):
    return 1


def get_meeting_override_ids(assignments):
    override_ids = set()
    for assignment in assignments:
        override_id = get_meeting_override_id(assignment.notes)
        if override_id:
            override_ids.add(override_id)
    return override_ids


def get_meeting_override_id(notes):
    if not notes:
        return None
    marker = notes.splitlines()[0].strip()
    if not marker.startswith(MEETING_OVERRIDE_PREFIX):
        return None
    raw_id = marker[len(MEETING_OVERRIDE_PREFIX):].strip()
    return int(raw_id) if raw_id.isdigit() else None


def get_meeting_override_color(assignment):
    if assignment.lane != ScheduleAssignment.MEETING:
        return ''
    override_id = get_meeting_override_id(assignment.notes)
    if not override_id:
        return ''
    return DefaultMeeting.objects.filter(pk=override_id, is_active=True).values_list('color', flat=True).first() or ''


def get_roster_event_assignment_id(notes):
    if not notes:
        return None
    for line in notes.splitlines():
        marker = line.strip()
        if marker.startswith(ROSTER_EVENT_ASSIGNMENT_PREFIX):
            raw_id = marker[len(ROSTER_EVENT_ASSIGNMENT_PREFIX):].strip()
            return int(raw_id) if raw_id.isdigit() else None
    return None


def is_roster_event_assignment(assignment):
    return assignment.lane == ScheduleAssignment.ROSTER and bool(get_roster_event_assignment_id(assignment.notes))


def get_roster_event_assignment_data(assignment):
    if assignment.lane != ScheduleAssignment.ROSTER:
        return {}
    roster_event_id = get_roster_event_assignment_id(assignment.notes)
    if not roster_event_id:
        return {}
    return RosterEvent.objects.filter(pk=roster_event_id).values('id', 'title', 'color').first() or {}


def get_roster_member_conflict_person(member):
    if member.personnel:
        if member.personnel.pilot_id:
            return {
                'key': f'pilot:{member.personnel.pilot_id}',
                'name': member.personnel.name,
            }
        return {
            'key': f'personnel:{member.personnel_id}',
            'name': member.personnel.name,
        }
    if member.pilot:
        return {
            'key': f'pilot:{member.pilot_id}',
            'name': member.pilot.name,
        }
    return None


def build_roster_event_people_for_conflicts(assignments):
    roster_event_ids = {
        roster_event_id
        for roster_event_id in (
            get_roster_event_assignment_id(assignment.notes)
            for assignment in assignments
            if assignment.lane == ScheduleAssignment.ROSTER
        )
        if roster_event_id
    }
    if not roster_event_ids:
        return {}

    people_by_event = {}
    members = (
        RosterEventMember.objects
        .select_related('personnel__pilot', 'pilot')
        .filter(roster_event_id__in=roster_event_ids)
    )
    for member in members:
        person = get_roster_member_conflict_person(member)
        if not person:
            continue
        people_by_event.setdefault(member.roster_event_id, {})[person['key']] = person

    return {
        roster_event_id: list(people_by_key.values())
        for roster_event_id, people_by_key in people_by_event.items()
    }


def assign_stack_rows(items):
    grouped = {}
    for item in items:
        key = item.get('group_key') or f'{item.get("kind", "item")}-{item["id"]}'
        grouped.setdefault(key, []).append(item)

    placed_units = []
    for group_items in sorted(grouped.values(), key=get_stack_group_sort_key):
        group_items.sort(key=lambda item: (item.get('group_order', 0), item['id']))
        requested_row = max(1, int(group_items[0].get('vertical_row') or 1))
        display = group_items[0].get('group_display') or ScheduleAssignment.STACKED
        row_height = 1 if display == ScheduleAssignment.OVERLAY else sum(get_item_row_span(item) for item in group_items)
        item_ranges = [get_item_time_range(item) for item in group_items]
        start_index = min(item_range[0] for item_range in item_ranges)
        end_index = max(item_range[1] for item_range in item_ranges)
        base_row = find_open_stack_row(placed_units, requested_row, row_height, start_index, end_index)
        row_offset = 0
        for offset, item in enumerate(group_items):
            item['stack_row'] = base_row if display == ScheduleAssignment.OVERLAY else base_row + row_offset
            item['group_count'] = len(group_items)
            item['is_overlayed'] = display == ScheduleAssignment.OVERLAY
            if display != ScheduleAssignment.OVERLAY:
                row_offset += get_item_row_span(item)
        placed_units.append({
            'row_start': base_row,
            'row_end': base_row + row_height,
            'start_index': start_index,
            'end_index': end_index,
        })
    return items


def get_stack_group_sort_key(group_items):
    first_item = group_items[0]
    item_ranges = [get_item_time_range(item) for item in group_items]
    return (
        min(item_range[0] for item_range in item_ranges),
        max(1, int(first_item.get('vertical_row') or 1)),
        first_item.get('id') or 0,
    )


def get_item_row_span(item):
    try:
        return max(1, min(12, int(item.get('display_height_rows') or 1)))
    except (TypeError, ValueError):
        return 1


def get_item_time_range(item):
    start_index = item['start_index']
    end_index = item['start_index'] + item['span']
    brief_start = item.get('brief_start_index') or 0
    brief_span = item.get('brief_span') or 0
    debrief_start = item.get('debrief_start_index') or 0
    debrief_span = item.get('debrief_span') or 0
    if brief_start and brief_span:
        start_index = min(start_index, brief_start)
        end_index = max(end_index, brief_start + brief_span)
    if debrief_start and debrief_span:
        start_index = min(start_index, debrief_start)
        end_index = max(end_index, debrief_start + debrief_span)
    return start_index, end_index


def find_open_stack_row(placed_units, requested_row, row_height, start_index, end_index):
    row = requested_row
    while any(stack_units_overlap(unit, row, row_height, start_index, end_index) for unit in placed_units):
        row += 1
    return row


def stack_units_overlap(unit, row, row_height, start_index, end_index):
    time_overlaps = start_index < unit['end_index'] and end_index > unit['start_index']
    row_overlaps = row < unit['row_end'] and row + row_height > unit['row_start']
    return time_overlaps and row_overlaps


def get_recurring_planned_flow_codes(selected_date, schedule_codes, assignments):
    existing_code_ids = {
        assignment.code_id
        for assignment in assignments
        if assignment.schedule_date == selected_date and assignment.code_id
    }
    return [
        code
        for code in schedule_codes
        if code.code_type in (ScheduleCode.DUTY, ScheduleCode.SNIV)
        and code.recurrence != ScheduleCode.RECURRENCE_NONE
        and code.recurs_on(selected_date)
        and code.default_start_time
        and code.default_end_time
        and code.id not in existing_code_ids
    ]


def ensure_recurring_planned_flow_assignments(selected_date, schedule_codes, assignments, user=None):
    created = ensure_recurring_template_assignments(selected_date, user)
    for code in get_recurring_planned_flow_codes(selected_date, schedule_codes, assignments):
        assignment = ScheduleAssignment.objects.create(
            schedule_date=selected_date,
            lane=ScheduleAssignment.PLANNED_FLOW,
            start_time=code.default_start_time,
            end_time=code.default_end_time,
            code=code,
            title=code.label,
            notes=code.notes,
            created_by=user if getattr(user, 'is_authenticated', False) else None,
        )
        created.append(assignment)
    return created


def build_schedule_item(assignment, timeline, selected_date=None):
    flight_codes = [
        [str(code.pk), code.code, format_decimal_hours(code.brief_hours),
         format_decimal_hours(code.debrief_hours), str(code.brief_debrief_transparency)]
        for code in assignment.get_assigned_codes()
        if assignment.lane == ScheduleAssignment.FLIGHTS and code.code_type == ScheduleCode.EVENT
    ]
    visible_start_time, visible_end_time = get_visible_assignment_times(assignment, selected_date)
    start_index = get_slot_index(visible_start_time, timeline)
    span = get_slot_span(visible_start_time, visible_end_time)
    subtitle_parts = []
    is_note = is_note_assignment(assignment)
    if assignment.code and assignment.code.code_type != ScheduleCode.AIRSPACE:
        if assignment.code.code_type not in (ScheduleCode.DUTY, ScheduleCode.MX, *S_SHOP_CODE_TYPE_VALUES):
            subtitle_parts.append(assignment.code.code)
    selected_airspace_options = list(assignment.airspace_subselections.all()) if assignment.pk else []
    if selected_airspace_options:
        subtitle_parts.append(', '.join(option.name for option in selected_airspace_options))
    elif assignment.airspace_subselection:
        subtitle_parts.append(assignment.airspace_subselection.name)
    if assignment.external_agency:
        subtitle_parts.append(assignment.external_agency.name)
    if assignment.external_status:
        subtitle_parts.append(assignment.external_status.label)
    if (
        assignment.code
        and assignment.code.code_type == ScheduleCode.AIRSPACE
        and assignment.airspace_status != ScheduleAssignment.AIRSPACE_UNRESERVED
    ):
        subtitle_parts.append(dict(ScheduleAssignment.AIRSPACE_STATUS_CHOICES).get(assignment.airspace_status, 'Unreserved'))
    if assignment.code and assignment.code.code_type == ScheduleCode.MX and assignment.code.location:
        subtitle_parts.append(assignment.code.location)
    if assignment.code and assignment.code.code_type == ScheduleCode.MX and assignment.departure_airport:
        subtitle_parts.append(assignment.departure_airport)
    visible_notes = get_visible_assignment_notes(assignment.notes)
    if visible_notes:
        subtitle_parts.append(visible_notes)
    is_planned_flow = assignment.lane == ScheduleAssignment.PLANNED_FLOW
    is_sniv = is_sniv_assignment(assignment)
    roster_event_data = get_roster_event_assignment_data(assignment)
    code_type = 'roster' if roster_event_data else (assignment.code.code_type if assignment.code else '')
    external_poc = parse_external_agency_poc(assignment.notes)
    display_color = assignment.display_color
    meeting_override_color = get_meeting_override_color(assignment)
    if meeting_override_color:
        display_color = meeting_override_color
    elif roster_event_data:
        display_color = roster_event_data.get('color') or display_color
    elif code_type == ScheduleCode.DUTY:
        display_color = assignment.code.color if assignment.pilot and assignment.code else UNASSIGNED_FLIGHT_COLOR
    elif code_type in S_SHOP_CODE_TYPE_VALUES:
        display_color = assignment.code.color if assignment.code else display_color
    elif assignment.external_agency:
        display_color = assignment.external_status.color if assignment.external_status else '#6c757d'
    elif code_type == ScheduleCode.AIRSPACE:
        display_color = AIRSPACE_STATUS_COLORS.get(assignment.airspace_status, display_color)
    elif assignment.lane in (ScheduleAssignment.FLIGHTS, ScheduleAssignment.SIMULATOR):
        display_color = get_pilot_node_color(assignment.pilot)
    has_brief_debrief = has_visual_brief_debrief(assignment)
    brief_slots = get_assignment_brief_slots(assignment) if has_brief_debrief else 0
    debrief_slots = get_assignment_debrief_slots(assignment) if has_brief_debrief else 0
    timeline_end_index = len(timeline) + 1
    brief_start_index = max(1, start_index - brief_slots) if brief_slots else 0
    brief_span = max(0, start_index - brief_start_index) if brief_slots else 0
    debrief_start_index = start_index + span if debrief_slots else 0
    debrief_end_index = min(timeline_end_index, debrief_start_index + debrief_slots) if debrief_slots else 0
    debrief_span = max(0, debrief_end_index - debrief_start_index) if debrief_slots else 0
    node_span = max(1, span)
    brief_width_percent = round((brief_span / node_span) * 100, 4) if brief_span else 0
    debrief_width_percent = round((debrief_span / node_span) * 100, 4) if debrief_span else 0
    if is_note:
        display_color = NOTE_NODE_COLOR
    subtitle = '' if is_sniv or is_note else ' | '.join(subtitle_parts)
    scl_configurations = [[str(configuration.pk), configuration.code] for configuration in assignment.get_assigned_scls()]
    return {
        'kind': 'assignment',
        'id': assignment.id,
        'lane': assignment.lane,
        'title': assignment.display_title,
        'node_line': build_node_line(assignment, is_sniv),
        'raw_title': assignment.title,
        'subtitle': subtitle,
        'color': display_color,
        'start_index': start_index,
        'span': span,
        'start_label': visible_start_time.strftime('%H%M'),
        'end_label': visible_end_time.strftime('%H%M'),
        'start_value': visible_start_time.strftime('%H:%M'),
        'end_value': visible_end_time.strftime('%H:%M'),
        'pilot_id': assignment.pilot_id or '',
        'pilot_name': assignment.pilot.name if assignment.pilot else '',
        'secondary_pilot_id': assignment.secondary_pilot_id or '',
        'secondary_pilot_name': assignment.secondary_pilot.name if assignment.secondary_pilot else '',
        'is_grouped': bool(assignment.pilot_id and assignment.secondary_pilot_id),
        'group_key': assignment.group_key,
        'group_label': '' if assignment.lane in (ScheduleAssignment.FLIGHTS, ScheduleAssignment.SIMULATOR) else assignment.group_label,
        'group_display': assignment.group_display,
        'group_order': assignment.group_order,
        'vertical_row': assignment.vertical_row,
        'display_height_rows': max(1, min(12, assignment.display_height_rows if is_note else 1)),
        'group_count': 1,
        'is_overlayed': False,
        'qualification_rank': get_assignment_qualification_rank(assignment),
        'code_id': assignment.code_id or '',
        'scl_configuration_id': assignment.scl_configuration_id or '',
        'scl_configuration_code': assignment.scl_configuration.code if assignment.scl_configuration_id else '',
        'scl_configurations': scl_configurations,
        'scl_configurations_json': json.dumps(scl_configurations),
        'scl_configuration_ids': ','.join(configuration[0] for configuration in scl_configurations),
        'simulator_spins_id': assignment.simulator_spins_id or '',
        'simulator_spins_title': assignment.simulator_spins.title if assignment.simulator_spins_id else '',
        'simulator_console_operator_id': assignment.simulator_console_operator_id or '',
        'simulator_console_operator_name': assignment.simulator_console_operator.name if assignment.simulator_console_operator_id else 'CIP',
        'code_ids': [code[0] for code in flight_codes],
        'flight_codes': flight_codes,
        'flight_codes_json': json.dumps(flight_codes),
        'code_type': code_type,
        'is_note': is_note,
        'is_planned_flow': is_planned_flow,
        'is_sniv': is_sniv,
        'has_brief_debrief': has_brief_debrief,
        'brief_slots': brief_slots,
        'brief_hours': format_decimal_hours(get_assignment_hours_value(assignment, 'brief_hours')),
        'debrief_slots': debrief_slots,
        'debrief_hours': format_decimal_hours(get_assignment_hours_value(assignment, 'debrief_hours')),
        'brief_start_index': brief_start_index,
        'brief_span': brief_span,
        'brief_width_percent': brief_width_percent,
        'debrief_start_index': debrief_start_index,
        'debrief_span': debrief_span,
        'debrief_width_percent': debrief_width_percent,
        'brief_debrief_opacity': get_code_brief_debrief_opacity(assignment.code) if has_brief_debrief else 0.45,
        'airspace_subselection_id': assignment.airspace_subselection_id or '',
        'airspace_subselection_ids': [option.id for option in selected_airspace_options],
        'airspace_subselection_ids_csv': ','.join(str(option.id) for option in selected_airspace_options),
        'airspace_status': assignment.airspace_status,
        'airspace_status_label': get_airspace_status_label(assignment),
        'external_agency_id': assignment.external_agency_id or '',
        'external_status_id': assignment.external_status_id or '',
        'external_poc_name': external_poc['poc_name'],
        'external_poc_number': external_poc['poc_number'],
        'external_poc_email': external_poc['poc_email'],
        'departure_airport': assignment.departure_airport,
        'arrival_airport': assignment.arrival_airport,
        'start_weather': assignment.start_weather,
        'end_weather': assignment.end_weather,
        'start_weather_label': get_weather_label(assignment.start_weather),
        'end_weather_label': get_weather_label(assignment.end_weather),
        'meeting_attendees': assignment.meeting_attendees,
        'meeting_poc': assignment.meeting_poc,
        'notes': visible_notes,
        'is_compact': span <= 2,
    }


def get_visible_assignment_notes(notes):
    if not notes or notes.startswith(MEETING_OVERRIDE_PREFIX):
        return ''
    lines = [
        line for line in notes.splitlines()
        if line.strip() != NOTE_NODE_MARKER
        and not line.strip().startswith(MONTHLY_EXTERNAL_ASSIGNMENT_PREFIX)
        and not line.strip().startswith(MONTHLY_FLOW_ASSIGNMENT_PREFIX)
        and not line.strip().startswith(ROSTER_EVENT_ASSIGNMENT_PREFIX)
        and not line.strip().startswith(LEAD_REHACK_CODE_PREFIX)
        and not is_external_agency_meta_line(line)
    ]
    return '\n'.join(lines).strip()


def build_node_line(assignment, is_sniv=False):
    if is_sniv:
        return assignment.display_title
    if is_note_assignment(assignment):
        note_text = get_note_assignment_text(assignment.notes)
        first_line = next((line.strip() for line in note_text.splitlines() if line.strip()), '')
        return first_line or NOTE_NODE_TITLE
    if assignment.code and assignment.code.code_type == ScheduleCode.AIRSPACE:
        return assignment.code.label or assignment.code.code
    if assignment.code and assignment.code.code_type in (ScheduleCode.MX, *S_SHOP_CODE_TYPE_VALUES):
        return assignment.display_title
    if assignment.code and assignment.code.code_type == ScheduleCode.DUTY:
        if assignment.pilot:
            return f'{assignment.display_title} | {assignment.pilot.name}'
        return assignment.display_title
    if assignment.external_agency:
        return assignment.external_agency.name

    if assignment.lane == ScheduleAssignment.FLIGHTS:
        labels = [code.code for code in assignment.get_assigned_codes()]
        lead_code = get_assignment_lead_rehack_code(assignment)
        if lead_code:
            labels.append(lead_code)
        labels = sorted(set(labels), key=flight_code_sort_key)
        names = [pilot.name for pilot in (assignment.secondary_pilot, assignment.pilot) if pilot]
        if not names and assignment.title and assignment.title not in labels:
            names.append(assignment.title)
        return ' | '.join(names + ([', '.join(labels)] if labels else [])) or assignment.display_title

    parts = []
    if assignment.secondary_pilot:
        parts.append(assignment.secondary_pilot.name)
    if assignment.pilot:
        parts.append(assignment.pilot.name)
    if not parts:
        title_is_flight_code = (
            assignment.lane == ScheduleAssignment.FLIGHTS
            and assignment.code
            and assignment.code.code_type == ScheduleCode.EVENT
            and assignment.display_title == assignment.code.code
        )
        if not title_is_flight_code:
            parts.append(assignment.display_title)
    if assignment.code and assignment.code.code_type not in (ScheduleCode.DUTY, ScheduleCode.SNIV):
        parts.append(assignment.code.code)
    lead_rehack_code = get_assignment_lead_rehack_code(assignment)
    if lead_rehack_code:
        parts.append(lead_rehack_code)
    return ' | '.join(part for part in parts if part)


def get_assignment_lead_rehack_code(assignment):
    return get_lead_rehack_code_from_notes(assignment.notes)


def get_lead_rehack_code_from_notes(notes):
    for line in (notes or '').splitlines():
        line = line.strip()
        if line.startswith(LEAD_REHACK_CODE_PREFIX):
            return line[len(LEAD_REHACK_CODE_PREFIX):].strip()
    return ''


def set_lead_rehack_code_in_notes(notes, rehack_code):
    visible_lines = [
        line.rstrip()
        for line in (notes or '').splitlines()
        if not line.strip().startswith(LEAD_REHACK_CODE_PREFIX)
    ]
    if rehack_code:
        visible_lines.insert(0, f'{LEAD_REHACK_CODE_PREFIX}{rehack_code}')
    return '\n'.join(line for line in visible_lines if line.strip()).strip()


def get_pilot_node_color(pilot):
    if not pilot:
        return UNASSIGNED_FLIGHT_COLOR
    return pilot.color or UNASSIGNED_FLIGHT_COLOR


def get_visible_assignment_times(assignment, selected_date=None):
    if not selected_date:
        return assignment.start_time, assignment.end_time

    start_dt, end_dt = get_assignment_datetimes(assignment)
    day_start = datetime.combine(selected_date, time(SCHEDULE_START_HOUR, 0))
    day_end = datetime.combine(selected_date + timedelta(days=1), time(0, 0))
    visible_start = max(start_dt, day_start)
    visible_end = min(end_dt, day_end)
    if visible_end <= visible_start:
        return assignment.start_time, assignment.end_time
    return visible_start.time(), visible_end.time()


def get_airspace_status_label(assignment):
    if not assignment.airspace_status or assignment.airspace_status == ScheduleAssignment.AIRSPACE_UNRESERVED:
        return ''
    return dict(ScheduleAssignment.AIRSPACE_STATUS_CHOICES).get(assignment.airspace_status, '')


def has_visual_brief_debrief(assignment):
    if assignment.lane not in (ScheduleAssignment.FLIGHTS, ScheduleAssignment.SIMULATOR):
        return False
    if not assignment.code:
        return False
    if (assignment.title or '').upper() in ('BRIEF', 'DEBRIEF'):
        return False
    if assignment.code and assignment.code.code_type == ScheduleCode.MX:
        return False
    if assignment.external_agency_id:
        return False
    return bool(get_assignment_brief_slots(assignment) or get_assignment_debrief_slots(assignment))


def get_code_hours_slots(code, field_name):
    if not code:
        return 0
    value = getattr(code, field_name, 0) or 0
    try:
        minutes = float(value) * 60
    except (TypeError, ValueError):
        return 0
    if minutes <= 0:
        return 0
    return max(1, math.ceil(minutes / SLOT_MINUTES))


def get_assignment_hours_value(assignment, field_name):
    if not assignment:
        return 0
    override = getattr(assignment, f'{field_name}_override', None)
    if override is not None:
        return override
    if not assignment.code:
        return 0
    return getattr(assignment.code, field_name, 0) or 0


def get_assignment_hours_slots(assignment, field_name):
    value = get_assignment_hours_value(assignment, field_name)
    try:
        minutes = float(value) * 60
    except (TypeError, ValueError):
        return 0
    if minutes <= 0:
        return 0
    return max(1, math.ceil(minutes / SLOT_MINUTES))


def get_assignment_brief_slots(assignment):
    return get_assignment_hours_slots(assignment, 'brief_hours')


def get_assignment_debrief_slots(assignment):
    return get_assignment_hours_slots(assignment, 'debrief_hours')


def get_code_brief_slots(code):
    return get_code_hours_slots(code, 'brief_hours')


def get_code_debrief_slots(code):
    return get_code_hours_slots(code, 'debrief_hours')


def get_code_brief_debrief_opacity(code):
    if not code:
        return 0.45
    try:
        transparency = int(getattr(code, 'brief_debrief_transparency', 55) or 0)
    except (TypeError, ValueError):
        transparency = 55
    transparency = min(90, max(0, transparency))
    return round(max(0.1, 1 - (transparency / 100)), 2)


def get_weather_label(value):
    return dict(ScheduleAssignment.WEATHER_CHOICES).get(value, '')


def get_assignment_qualification_rank(assignment):
    ranks = []
    if assignment.pilot:
        ranks.append(assignment.pilot.qualification_rank)
    if assignment.secondary_pilot:
        ranks.append(assignment.secondary_pilot.qualification_rank)
    return max(ranks or [0])


def build_meeting_item(meeting, timeline):
    return {
        'kind': 'meeting',
        'id': meeting.id,
        'meeting_id': meeting.id,
        'lane': ScheduleAssignment.MEETING,
        'title': meeting.title,
        'node_line': meeting.title,
        'raw_title': meeting.title,
        'subtitle': meeting.recurrence_summary,
        'color': meeting.color,
        'start_index': get_slot_index(meeting.start_time, timeline),
        'span': get_slot_span(meeting.start_time, meeting.end_time),
        'start_label': meeting.start_time.strftime('%H%M'),
        'end_label': meeting.end_time.strftime('%H%M'),
        'start_value': meeting.start_time.strftime('%H:%M'),
        'end_value': meeting.end_time.strftime('%H:%M'),
        'pilot_id': '',
        'pilot_name': '',
        'secondary_pilot_id': '',
        'secondary_pilot_name': '',
        'is_grouped': False,
        'group_key': '',
        'group_label': '',
        'group_display': '',
        'group_order': 0,
        'vertical_row': 1,
        'display_height_rows': 1,
        'group_count': 1,
        'is_overlayed': False,
        'qualification_rank': 0,
        'code_id': '',
        'code_type': '',
        'is_planned_flow': False,
        'is_sniv': False,
        'has_brief_debrief': False,
        'brief_slots': 0,
        'debrief_slots': 0,
        'airspace_subselection_id': '',
        'airspace_subselection_ids': [],
        'airspace_subselection_ids_csv': '',
        'airspace_status': '',
        'airspace_status_label': '',
        'external_agency_id': '',
        'external_status_id': '',
        'departure_airport': '',
        'arrival_airport': '',
        'start_weather': '',
        'end_weather': '',
        'start_weather_label': '',
        'end_weather_label': '',
        'meeting_attendees': meeting.attendees,
        'meeting_poc': meeting.poc,
        'notes': '',
        'is_compact': get_slot_span(meeting.start_time, meeting.end_time) <= 2,
    }


def build_roster_schedule_items(selected_date, timeline):
    day_start, day_end = get_local_day_bounds(selected_date)
    schedule_start = timezone.make_aware(datetime.combine(selected_date, time(SCHEDULE_START_HOUR, 0)))
    schedule_end = timezone.make_aware(datetime.combine(selected_date + timedelta(days=1), time(0, 0)))
    roster_events = RosterEvent.objects.filter(
        is_active=True,
        start_time__lt=day_end,
        end_time__gt=day_start,
    ).prefetch_related('members__personnel', 'members__pilot')
    items = []
    for roster_event in roster_events:
        lane_key = ScheduleAssignment.ROSTER
        local_start = timezone.localtime(roster_event.start_time)
        local_end = timezone.localtime(roster_event.end_time)
        visible_start = max(local_start, schedule_start)
        visible_end = min(local_end, schedule_end)
        if visible_end <= visible_start:
            visible_start = schedule_start
            visible_end = schedule_start + timedelta(hours=1)
        members = [member.display_name for member in roster_event.members.all() if member.display_name != 'No Personnel']
        member_count = len(members)
        subtitle = ', '.join(members) if members else 'No personnel.'
        notes = roster_event.description or subtitle
        items.append({
            'kind': 'roster',
            'id': roster_event.id,
            'meeting_id': '',
            'lane': lane_key,
            'title': roster_event.title,
            'node_line': f'{roster_event.title} [{member_count}]',
            'raw_title': roster_event.title,
            'subtitle': subtitle,
            'color': roster_event.color,
            'start_index': get_slot_index(visible_start.time(), timeline),
            'span': get_slot_span(visible_start.time(), visible_end.time()),
            'start_label': visible_start.strftime('%H%M'),
            'end_label': visible_end.strftime('%H%M'),
            'start_value': visible_start.strftime('%H:%M'),
            'end_value': visible_end.strftime('%H:%M'),
            'pilot_id': '',
            'pilot_name': '',
            'secondary_pilot_id': '',
            'secondary_pilot_name': '',
            'is_grouped': False,
            'group_key': '',
            'group_label': '',
            'group_display': '',
            'group_order': 0,
            'vertical_row': 1,
            'group_count': 1,
            'is_overlayed': False,
            'qualification_rank': 0,
            'code_id': '',
            'code_type': 'roster',
            'is_planned_flow': False,
            'is_sniv': False,
            'has_brief_debrief': False,
            'brief_slots': 0,
            'debrief_slots': 0,
            'airspace_subselection_id': '',
            'airspace_subselection_ids': [],
            'airspace_subselection_ids_csv': '',
            'airspace_status': '',
            'airspace_status_label': '',
            'external_agency_id': '',
            'external_status_id': '',
            'external_poc_name': '',
            'external_poc_number': '',
            'external_poc_email': '',
            'departure_airport': '',
            'arrival_airport': '',
            'start_weather': '',
            'end_weather': '',
            'start_weather_label': '',
            'end_weather_label': '',
            'notes': notes,
            'is_compact': get_slot_span(visible_start.time(), visible_end.time()) <= 2,
        })
    return items


def get_local_day_bounds(date_value):
    start = timezone.make_aware(datetime.combine(date_value, time(0, 0)))
    end = start + timedelta(days=1)
    return start, end


def get_slot_index(value, timeline):
    value_minutes = value.hour * 60 + value.minute
    start_minutes = SCHEDULE_START_HOUR * 60
    if value_minutes < start_minutes:
        value_minutes += 24 * 60
    index = math.floor((value_minutes - start_minutes) / SLOT_MINUTES) + 1
    return max(1, min(index, len(timeline)))


def get_slot_span(start, end):
    start_minutes = start.hour * 60 + start.minute
    end_minutes = end.hour * 60 + end.minute
    if end_minutes <= start_minutes:
        end_minutes += 24 * 60
    return max(1, math.ceil((end_minutes - start_minutes) / SLOT_MINUTES))


def get_preserved_drop_colors(request):
    raw_colors = request.POST.get('preserved_colors', '')
    if raw_colors:
        try:
            colors = json.loads(raw_colors)
        except (TypeError, ValueError):
            colors = {}
        if isinstance(colors, dict):
            return {str(key): str(value) for key, value in colors.items() if value}
    assignment_id = request.POST.get('assignment_id', '')
    preserved_color = (request.POST.get('preserved_color') or '').strip()
    if assignment_id and preserved_color:
        return {str(assignment_id): preserved_color}
    return {}


def apply_preserved_drop_color(item, preserved_colors):
    color = preserved_colors.get(str(item.get('id', '')))
    if color:
        item['color'] = color
    return item


def apply_posted_flight_node_details(request, assignment):
    if assignment.lane not in (ScheduleAssignment.FLIGHTS, ScheduleAssignment.SIMULATOR):
        return '', []

    update_fields = []
    code_id = request.POST.get('code_id')
    if code_id:
        try:
            code = ScheduleCode.objects.get(pk=code_id, is_active=True)
        except (ScheduleCode.DoesNotExist, TypeError, ValueError):
            return 'Selected code was not found.', []
        if assignment.lane == ScheduleAssignment.FLIGHTS and code.code_type != ScheduleCode.EVENT:
            return 'Flight nodes can only use flight event codes.', []
        if assignment.lane == ScheduleAssignment.SIMULATOR and code.code_type != ScheduleCode.SIMULATOR:
            return 'Simulator nodes can only use simulator codes.', []
        assignment.code = code
        assignment.title = ''
        update_fields.extend(['code', 'title'])

    if 'brief_hours' in request.POST:
        brief_hours = parse_decimal_hours(request.POST.get('brief_hours'))
        if request.POST.get('brief_hours', '').strip() and brief_hours is None:
            return 'Brief hours must be zero or a positive number.', []
        assignment.brief_hours_override = brief_hours
        update_fields.append('brief_hours_override')

    if 'debrief_hours' in request.POST:
        debrief_hours = parse_decimal_hours(request.POST.get('debrief_hours'))
        if request.POST.get('debrief_hours', '').strip() and debrief_hours is None:
            return 'Debrief hours must be zero or a positive number.', []
        assignment.debrief_hours_override = debrief_hours
        update_fields.append('debrief_hours_override')

    has_airport_fields = 'departure_airport' in request.POST or 'arrival_airport' in request.POST
    if assignment.lane == ScheduleAssignment.FLIGHTS and has_airport_fields:
        raw_departure = request.POST.get('departure_airport', assignment.departure_airport)
        raw_arrival = request.POST.get('arrival_airport', assignment.arrival_airport)
        departure_airport = normalize_airport(raw_departure)
        arrival_airport = normalize_airport(raw_arrival)
        if raw_departure and not departure_airport:
            return 'Invalid departure airport.', []
        if raw_arrival and not arrival_airport:
            return 'Invalid arrival airport.', []
        assignment.departure_airport = departure_airport
        assignment.arrival_airport = arrival_airport
        update_assignment_weather(assignment)
        update_fields.extend(['departure_airport', 'arrival_airport', 'start_weather', 'end_weather'])

    return '', update_fields


@method_decorator(require_POST, name='dispatch')
class PilotScheduleDropView(LoginRequiredMixin, View):
    def post(self, request, *args, **kwargs):
        if not can_manage_unit(request.user):
            return JsonResponse({'error': 'Only admins can update the pilot schedule.'}, status=403)

        node_type = request.POST.get('node_type', '')
        node_id = request.POST.get('node_id', '')
        assignment_id = request.POST.get('assignment_id', '')
        lane = request.POST.get('lane', ScheduleAssignment.FLIGHTS)
        raw_date = request.POST.get('date', '')
        raw_time = request.POST.get('time', '')
        try:
            vertical_row = max(1, int(request.POST.get('vertical_row') or 1))
        except (TypeError, ValueError):
            vertical_row = 1

        try:
            target_date = datetime.strptime(raw_date, '%Y-%m-%d').date()
            target_time = datetime.strptime(raw_time, '%H:%M').time()
        except (TypeError, ValueError):
            return JsonResponse({'error': 'Invalid schedule slot.'}, status=400)

        lane_keys = {lane_key for lane_key, _label in get_schedule_lanes()}
        if lane not in lane_keys:
            return JsonResponse({'error': 'Invalid schedule lane.'}, status=400)

        preserved_colors = get_preserved_drop_colors(request)
        if assignment_id:
            assignment = get_object_or_404(ScheduleAssignment, pk=assignment_id)
            assignment_is_note = is_note_assignment(assignment)
            assignment_is_duty_or_sniv = is_sniv_assignment(assignment) or bool(
                assignment.code and assignment.code.code_type in DUTY_SNIV_CODE_TYPES
            )
            if not current_unit().flies_aircraft and not assignment_is_note:
                return JsonResponse({'error': 'Only S-1 through S-6 notes can be placed on this schedule.'}, status=400)
            if not assignment_is_note and assignment.code and assignment.code.code_type in S_SHOP_CODE_TYPE_VALUES and lane != get_s_shop_lane_for_code_type(assignment.code.code_type):
                return JsonResponse({'error': get_s_shop_lane_error_for_code_type(assignment.code.code_type)}, status=400)
            if not assignment_is_note and is_s_shop_lane(lane) and not can_drop_assignment_in_s_shop_lane(assignment, lane):
                return JsonResponse({'error': 'S-shop lanes are managed from the S-shop pages.'}, status=400)
            if not assignment_is_note and is_roster_event_assignment(assignment) and lane != ScheduleAssignment.ROSTER:
                return JsonResponse({'error': 'S-1 roster nodes can only go in the S-1 dashboard dropdown.'}, status=400)
            if not assignment_is_note and lane == ScheduleAssignment.MAINTENANCE and not (assignment.code and assignment.code.code_type == ScheduleCode.MX):
                return JsonResponse({'error': 'Only MX nodes can go in Maintenance.'}, status=400)
            if not assignment_is_note and assignment_is_duty_or_sniv and lane != ScheduleAssignment.PLANNED_FLOW:
                return JsonResponse({'error': 'Duty and SNIV nodes can only go in Duties and Snivs.'}, status=400)
            if not assignment_is_note and assignment_has_pilot(assignment) and lane not in (ScheduleAssignment.FLIGHTS, ScheduleAssignment.SIMULATOR, ScheduleAssignment.PLANNED_FLOW):
                return JsonResponse({'error': 'Pilot flights can only go in Flights or Simulator.'}, status=400)
            if not assignment_is_note and lane == ScheduleAssignment.PLANNED_FLOW and not assignment_is_duty_or_sniv:
                return JsonResponse({'error': 'Only duty and SNIV nodes can go in Duties and Snivs.'}, status=400)
            if not assignment_is_note and assignment.code and assignment.code.code_type == ScheduleCode.MX and lane != ScheduleAssignment.MAINTENANCE:
                return JsonResponse({'error': 'MX nodes can only go in Maintenance.'}, status=400)
            if not assignment_is_note and assignment.code and assignment.code.code_type == ScheduleCode.AIRSPACE and lane != ScheduleAssignment.AIRSPACE:
                return JsonResponse({'error': 'Airspace nodes can only go in Airspace.'}, status=400)
            if not assignment_is_note and lane == ScheduleAssignment.AIRSPACE and (not assignment.code or assignment.code.code_type != ScheduleCode.AIRSPACE):
                return JsonResponse({'error': 'Only airspace nodes can go in Airspace.'}, status=400)
            if not assignment_is_note and assignment.external_agency_id and lane != get_external_agency_schedule_lane(assignment.external_agency):
                return JsonResponse({'error': get_external_agency_lane_error(assignment.external_agency)}, status=400)
            if not assignment_is_note and assignment.lane == ScheduleAssignment.MEETING and lane != ScheduleAssignment.MEETING:
                return JsonResponse({'error': 'Meetings can only go in Meeting.'}, status=400)
            if not assignment_is_note and lane == ScheduleAssignment.MEETING and not (assignment.lane == ScheduleAssignment.MEETING or (assignment.notes or '').startswith(MEETING_OVERRIDE_PREFIX)):
                return JsonResponse({'error': 'Only meeting nodes can go in Meeting.'}, status=400)
            duration = datetime.combine(target_date, assignment.end_time) - datetime.combine(target_date, assignment.start_time)
            if duration <= timedelta(0):
                duration += timedelta(days=1)
            moved_assignments = [assignment]
            if assignment.group_key:
                moved_assignments = list(ScheduleAssignment.objects.select_related('code').filter(group_key=assignment.group_key))
            has_flight_notes = any(is_flight_note_assignment(item) for item in moved_assignments)
            mixed_airspace_group = any(is_airspace_schedule_assignment(item) or is_flight_note_assignment(item) for item in moved_assignments) and any(is_copyable_flight(item) for item in moved_assignments)
            if mixed_airspace_group and lane != assignment.lane:
                return JsonResponse({'error': 'Grouped flights, airspace, and notes stay in their own schedule rows.'}, status=400)
            source_lane = assignment.lane
            row_shift = vertical_row - assignment.vertical_row
            time_shift = datetime.combine(target_date, target_time) - datetime.combine(assignment.schedule_date, assignment.start_time)
            for moved_assignment in moved_assignments:
                moved_assignment_is_note = is_note_assignment(moved_assignment)
                if not moved_assignment_is_note and moved_assignment.code and moved_assignment.code.code_type in S_SHOP_CODE_TYPE_VALUES and lane != get_s_shop_lane_for_code_type(moved_assignment.code.code_type):
                    return JsonResponse({'error': get_s_shop_lane_error_for_code_type(moved_assignment.code.code_type)}, status=400)
                if not moved_assignment_is_note and moved_assignment.external_agency_id and lane != get_external_agency_schedule_lane(moved_assignment.external_agency):
                    return JsonResponse({'error': get_external_agency_lane_error(moved_assignment.external_agency)}, status=400)
                if not moved_assignment_is_note and is_roster_event_assignment(moved_assignment) and lane != ScheduleAssignment.ROSTER:
                    return JsonResponse({'error': 'S-1 roster nodes can only go in the S-1 dashboard dropdown.'}, status=400)
                if mixed_airspace_group:
                    original_start = datetime.combine(moved_assignment.schedule_date, moved_assignment.start_time)
                    original_end = datetime.combine(moved_assignment.schedule_date, moved_assignment.end_time)
                    if original_end <= original_start:
                        original_end += timedelta(days=1)
                    moved_assignment.schedule_date = (original_start + time_shift).date()
                    moved_assignment.start_time = (original_start + time_shift).time()
                    moved_assignment.end_time = (original_end + time_shift).time()
                    if moved_assignment.lane == source_lane:
                        moved_assignment.vertical_row = max(1, moved_assignment.vertical_row + row_shift) if has_flight_notes else vertical_row
                else:
                    moved_assignment.schedule_date = target_date
                    moved_assignment.start_time = target_time
                    moved_assignment.end_time = (datetime.combine(target_date, target_time) + duration).time()
                    moved_assignment.lane = lane
                    moved_assignment.vertical_row = vertical_row
                update_fields = ['schedule_date', 'start_time', 'end_time', 'lane', 'vertical_row', 'updated_at']
                if moved_assignment.pk == assignment.pk:
                    detail_error, detail_update_fields = apply_posted_flight_node_details(request, moved_assignment)
                    if detail_error:
                        return JsonResponse({'error': detail_error}, status=400)
                    update_fields.extend(detail_update_fields)
                    assignment = moved_assignment
                moved_assignment.save(update_fields=list(dict.fromkeys(update_fields)))
        else:
            lane_error = validate_new_node_lane(node_type, node_id, lane)
            if lane_error:
                return JsonResponse({'error': lane_error}, status=400)
            assignment = create_assignment_from_node(
                node_type=node_type,
                node_id=node_id,
                target_date=target_date,
                target_time=target_time,
                vertical_row=vertical_row,
                lane=lane,
                user=request.user,
            )
            created_assignments = [assignment]

        response_item = apply_preserved_drop_color(build_schedule_item(assignment, build_timeline()), preserved_colors)
        response_items = [
            apply_preserved_drop_color(build_schedule_item(moved_assignment, build_timeline()), preserved_colors)
            for moved_assignment in (moved_assignments if assignment_id else created_assignments)
        ]
        return JsonResponse({
            'ok': True,
            'assignment_id': assignment.id,
            'item': response_item,
            'items': response_items,
        })


@method_decorator(require_POST, name='dispatch')
class PilotScheduleConnectView(LoginRequiredMixin, View):
    @transaction.atomic
    def post(self, request, *args, **kwargs):
        if not can_manage_unit(request.user):
            return JsonResponse({'error': 'Only admins can update the pilot schedule.'}, status=403)

        assignment = get_object_or_404(ScheduleAssignment, pk=request.POST.get('assignment_id'))
        node_type = request.POST.get('node_type', '')
        node_id = request.POST.get('node_id', '')

        if node_type == 'pilot':
            if assignment.external_agency_id:
                return JsonResponse({'error': 'External agency nodes do not use pilot assignments.'}, status=400)
            pilot = get_object_or_404(Pilot, pk=node_id, is_active=True)
            if assignment.lane not in (ScheduleAssignment.FLIGHTS, ScheduleAssignment.SIMULATOR):
                return JsonResponse({'error': 'Pilot names can only go in Flights or Simulator.'}, status=400)
            assignment.pilot = pilot
            assignment.secondary_pilot = None
            assignment.title = ''
            lead_error, assignments = save_assignment_with_group_lead_rehack(
                assignment,
                ['pilot', 'secondary_pilot', 'title', 'updated_at'],
            )
            if lead_error:
                return JsonResponse({'error': lead_error}, status=400)
            if len(assignments) > 1:
                return JsonResponse({
                    'ok': True,
                    'items': [build_schedule_item(item, build_timeline()) for item in assignments],
                })
        elif node_type == 'code':
            code = get_object_or_404(ScheduleCode, pk=node_id, is_active=True)
            if code.code_type in S_SHOP_CODE_TYPE_VALUES:
                return JsonResponse({'error': get_s_shop_lane_error_for_code_type(code.code_type)}, status=400)
            if code.code_type == ScheduleCode.MX and assignment.lane in (ScheduleAssignment.FLIGHTS, ScheduleAssignment.SIMULATOR):
                mx_assignment = create_mx_at_end_of_assignment(assignment, code, request.user)
                return JsonResponse({
                    'ok': True,
                    'items': [
                        build_schedule_item(assignment, build_timeline()),
                        build_schedule_item(mx_assignment, build_timeline()),
                    ],
                })
            if code.code_type == ScheduleCode.MX:
                return JsonResponse({'error': 'MX nodes can only be attached to Flights or Simulator.'}, status=400)
            if code.code_type == ScheduleCode.AIRSPACE and assignment.lane != ScheduleAssignment.AIRSPACE:
                return JsonResponse({'error': 'Airspace nodes can only go in Airspace.'}, status=400)
            selected_codes = None
            code_update_fields = {'code', 'airspace_subselection', 'lane', 'title', 'updated_at'}
            if code.code_type == ScheduleCode.EVENT and assignment.lane == ScheduleAssignment.FLIGHTS:
                selected_codes = {item.pk: item for item in assignment.get_assigned_codes() if item.code_type == ScheduleCode.EVENT}
                selected_codes[code.pk] = code
                selected_codes = sorted(selected_codes.values(), key=lambda item: flight_code_sort_key(item.code))
                if assignment.code_id and assignment.code_id != selected_codes[0].pk:
                    for field, value in get_shared_flight_values(assignment).items():
                        if field in ('brief_hours_override', 'debrief_hours_override'):
                            setattr(assignment, field, value)
                            code_update_fields.add(field)
            assignment.code = selected_codes[0] if selected_codes else code
            assignment.title = ''
            if code.code_type != ScheduleCode.AIRSPACE:
                assignment.airspace_subselection = None
                assignment.airspace_subselections.clear()
            if code.code_type == ScheduleCode.SIMULATOR:
                assignment.lane = ScheduleAssignment.SIMULATOR
            elif code.code_type == ScheduleCode.AIRSPACE:
                assignment.lane = ScheduleAssignment.AIRSPACE
            lead_error, assignments = save_assignment_with_group_lead_rehack(
                assignment,
                code_update_fields,
            )
            if lead_error:
                transaction.set_rollback(True)
                return JsonResponse({'error': lead_error}, status=400)
            if selected_codes is not None:
                assignment.additional_codes.set(selected_codes[1:])
            elif assignment.lane != ScheduleAssignment.FLIGHTS:
                assignment.additional_codes.clear()
            if len(assignments) > 1:
                return JsonResponse({
                    'ok': True,
                    'items': [build_schedule_item(item, build_timeline()) for item in assignments],
                })
        elif node_type == 'external_agency':
            agency = get_object_or_404(ExternalAgency, pk=node_id, is_active=True)
            if assignment.lane != get_external_agency_schedule_lane(agency):
                return JsonResponse({'error': get_external_agency_lane_error(agency)}, status=400)
            assignment.external_agency = agency
            if not assignment.title and not assignment.pilot_id and not assignment.code_id:
                assignment.title = agency.name
            if not assignment.external_status_id:
                assignment.external_status = get_default_external_agency_status()
            assignment.save(update_fields=['external_agency', 'external_status', 'title', 'updated_at'])
        else:
            return JsonResponse({'error': 'Drag a pilot, code, or external agency onto the schedule node.'}, status=400)

        return JsonResponse({
            'ok': True,
            'item': build_schedule_item(assignment, build_timeline()),
        })


def create_mx_at_end_of_assignment(assignment, code, user):
    _start_dt, end_dt = get_assignment_datetimes(assignment)
    duration = get_code_default_duration(code, 60)
    group_key = assignment.group_key or str(uuid.uuid4())
    if not assignment.group_key:
        assignment.group_key = group_key
        assignment.group_label = assignment.group_label or assignment.display_title
        assignment.save(update_fields=['group_key', 'group_label', 'updated_at'])
    return ScheduleAssignment.objects.create(
        schedule_date=end_dt.date(),
        lane=ScheduleAssignment.MAINTENANCE,
        start_time=end_dt.time(),
        end_time=(end_dt + duration).time(),
        code=code,
        title=code.label,
        notes=code.notes,
        departure_airport=assignment.arrival_airport or assignment.departure_airport,
        group_key=group_key,
        group_label=assignment.group_label,
        group_order=assignment.group_order + 10,
        vertical_row=assignment.vertical_row,
        created_by=user,
    )


@method_decorator(require_POST, name='dispatch')
class PilotScheduleResizeView(LoginRequiredMixin, View):
    def post(self, request, *args, **kwargs):
        if not can_manage_unit(request.user):
            return JsonResponse({'error': 'Only admins can resize schedule nodes.'}, status=403)

        assignment = get_object_or_404(ScheduleAssignment, pk=request.POST.get('assignment_id'))
        is_note_node = is_note_assignment(assignment)
        raw_end_time = request.POST.get('end_time', '')
        try:
            end_time = datetime.strptime(raw_end_time, '%H:%M').time()
        except (TypeError, ValueError):
            return JsonResponse({'error': 'Invalid ending time.'}, status=400)

        start_minutes = assignment.start_time.hour * 60 + assignment.start_time.minute
        end_minutes = end_time.hour * 60 + end_time.minute
        if end_minutes <= start_minutes:
            end_minutes += 24 * 60
        if end_minutes - start_minutes < SLOT_MINUTES:
            return JsonResponse({'error': 'Schedule nodes must be at least 15 minutes long.'}, status=400)

        assignments = [assignment]
        if assignment.group_key and is_groupable_flight_sim_assignment(assignment):
            assignments = list(ScheduleAssignment.objects.select_related(
                'pilot',
                'secondary_pilot',
                'code',
                'external_agency',
                'external_status',
            ).filter(group_key=assignment.group_key, lane=assignment.lane))
            assignments = [item for item in assignments if is_groupable_flight_sim_assignment(item)]

        for grouped_assignment in assignments:
            if grouped_assignment.pk == assignment.pk:
                assignment = grouped_assignment
                break

        detail_error, detail_update_fields = apply_posted_flight_node_details(request, assignment)
        if detail_error:
            return JsonResponse({'error': detail_error}, status=400)

        display_height_rows = assignment.display_height_rows
        if is_note_node:
            try:
                display_height_rows = max(1, min(12, int(request.POST.get('display_height_rows') or display_height_rows or 1)))
            except (TypeError, ValueError):
                return JsonResponse({'error': 'Invalid note height.'}, status=400)

        for grouped_assignment in assignments:
            grouped_assignment.start_time = assignment.start_time
            grouped_assignment.end_time = end_time
            update_fields = ['start_time', 'end_time', 'updated_at']
            if grouped_assignment.pk == assignment.pk:
                if is_note_node:
                    grouped_assignment.display_height_rows = display_height_rows
                    update_fields.append('display_height_rows')
                update_fields.extend(detail_update_fields)
            grouped_assignment.save(update_fields=list(dict.fromkeys(update_fields)))

        items = [build_schedule_item(item, build_timeline()) for item in assignments]
        if len(items) > 1:
            return JsonResponse({'ok': True, 'items': items})
        return JsonResponse({'ok': True, 'item': items[0]})


@method_decorator(require_POST, name='dispatch')
class ExternalAgencyStatusUpdateView(LoginRequiredMixin, View):
    def post(self, request, *args, **kwargs):
        if not can_manage_unit(request.user):
            return JsonResponse({'error': 'Only admins can update external agency status.'}, status=403)

        assignment = get_object_or_404(ScheduleAssignment, pk=request.POST.get('assignment_id'))
        status = get_optional_model(ExternalAgencyStatus, request.POST.get('status_id')) or get_default_external_agency_status()
        assignment.external_status = status
        assignment.save(update_fields=['external_status', 'updated_at'])
        return JsonResponse({'ok': True, 'item': build_schedule_item(assignment, build_timeline())})


@method_decorator(require_POST, name='dispatch')
class ExternalAgencyPocUpdateView(LoginRequiredMixin, View):
    def post(self, request, *args, **kwargs):
        if not can_manage_unit(request.user):
            return JsonResponse({'error': 'Only admins can update external agency POC information.'}, status=403)

        assignment = get_object_or_404(ScheduleAssignment, pk=request.POST.get('assignment_id'), external_agency__isnull=False)
        assignment.notes = build_external_agency_poc_notes(
            assignment.notes,
            poc_name=(request.POST.get('poc_name') or '').strip(),
            poc_number=(request.POST.get('poc_number') or '').strip(),
            poc_email=(request.POST.get('poc_email') or '').strip(),
            visible_notes=(request.POST.get('notes') or '').strip() if 'notes' in request.POST else None,
        )
        assignment.save(update_fields=['notes', 'updated_at'])
        item = build_schedule_item(assignment, build_timeline())
        item['notes'] = get_external_agency_visible_notes(assignment.notes)
        return JsonResponse({'ok': True, 'item': item})


@method_decorator(require_POST, name='dispatch')
class AirspaceSubSelectionUpdateView(LoginRequiredMixin, View):
    def post(self, request, *args, **kwargs):
        if not can_manage_unit(request.user):
            return JsonResponse({'error': 'Only admins can update airspace sub selections.'}, status=403)

        assignment = get_object_or_404(ScheduleAssignment, pk=request.POST.get('assignment_id'))
        if 'notes' in request.POST and (not assignment.code_id or assignment.code.code_type != ScheduleCode.AIRSPACE):
            return JsonResponse({'error': 'Notes on this control are only for airspace nodes.'}, status=400)
        raw_ids = request.POST.get('subselection_ids', '')
        if not raw_ids and request.POST.get('subselection_id'):
            raw_ids = request.POST.get('subselection_id')
        ids = []
        for raw_id in raw_ids.split(','):
            raw_id = raw_id.strip()
            if raw_id.isdigit():
                ids.append(int(raw_id))

        if ids and not assignment.code_id:
            return JsonResponse({'error': 'Choose an airspace before selecting options.'}, status=400)

        subselections = list(AirspaceSubSelection.objects.filter(pk__in=ids, is_active=True))
        if len(subselections) != len(set(ids)):
            return JsonResponse({'error': 'One or more airspace options could not be found.'}, status=400)
        if any(subselection.airspace_id != assignment.code_id for subselection in subselections):
            return JsonResponse({'error': 'One or more options do not belong to this airspace.'}, status=400)

        status = request.POST.get('airspace_status') or assignment.airspace_status
        valid_statuses = {value for value, _label in ScheduleAssignment.AIRSPACE_STATUS_CHOICES}
        if status not in valid_statuses:
            return JsonResponse({'error': 'Choose a valid airspace status.'}, status=400)

        assignment.airspace_subselection = subselections[0] if subselections else None
        assignment.airspace_status = status
        update_fields = ['airspace_subselection', 'airspace_status', 'updated_at']
        if 'notes' in request.POST:
            assignment.notes = (request.POST.get('notes') or '').strip()
            update_fields.append('notes')
        assignment.save(update_fields=update_fields)
        assignment.airspace_subselections.set(subselections)
        return JsonResponse({'ok': True, 'item': build_schedule_item(assignment, build_timeline())})


@method_decorator(require_POST, name='dispatch')
class ScheduleWeatherUpdateView(LoginRequiredMixin, View):
    def post(self, request, *args, **kwargs):
        if not can_manage_unit(request.user):
            return JsonResponse({'error': 'Only admins can update flight weather.'}, status=403)

        assignment = get_object_or_404(ScheduleAssignment, pk=request.POST.get('assignment_id'))
        original_group_values = get_shared_flight_values(assignment)
        departure_airport = normalize_airport(request.POST.get('departure_airport', assignment.departure_airport))
        arrival_airport = normalize_airport(request.POST.get('arrival_airport', assignment.arrival_airport))
        if request.POST.get('departure_airport') and not departure_airport:
            return JsonResponse({'error': 'Invalid departure airport.'}, status=400)
        if request.POST.get('arrival_airport') and not arrival_airport:
            return JsonResponse({'error': 'Invalid arrival airport.'}, status=400)

        assignment.departure_airport = departure_airport
        assignment.arrival_airport = arrival_airport
        weather_result = update_assignment_weather(assignment)
        update_fields = {
            'departure_airport',
            'arrival_airport',
            'start_weather',
            'end_weather',
            'updated_at',
        }
        shared_values = get_changed_shared_flight_values(assignment, original_group_values, update_fields)
        with transaction.atomic():
            assignments = get_flight_group_assignments(assignment)
            save_flight_group_fields(assignment, assignments, update_fields, shared_values)
        return JsonResponse({
            'ok': True,
            'item': build_schedule_item(assignment, build_timeline()),
            'items': [build_schedule_item(item, build_timeline()) for item in assignments],
            'weather': weather_result,
            'sun_events': build_current_sun_events(assignment.schedule_date),
            'flight_weather_rows': build_current_flight_weather_rows(assignment.schedule_date),
        })


class ScheduleRecurrenceView(LoginRequiredMixin, View):
    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated and not can_manage_unit(request.user):
            return JsonResponse({'error': 'Approved admin access is required for this unit.'}, status=403)
        return super().dispatch(request, *args, **kwargs)

    def get(self, request, *args, **kwargs):
        assignment = get_optional_model(ScheduleAssignment, request.GET.get('assignment_id'))
        if not assignment:
            raise Http404('Node not found.')
        return JsonResponse({'recurrence': serialize_recurrence(assignment.recurrence)})

    @transaction.atomic
    def post(self, request, *args, **kwargs):
        assignment = get_optional_model(ScheduleAssignment, request.POST.get('assignment_id'))
        if not assignment:
            raise Http404('Node not found.')
        stop = request.POST.get('action') == 'stop'
        rule = assignment.recurrence
        if rule and (rule.code_id or rule.agency_id or rule.roster_event_id):
            return JsonResponse({'error': 'Edit recurrence on the Add Node page.'}, status=400)
        if stop:
            values = {}
        else:
            form = ScheduleRecurrenceForm(request.POST)
            if not form.is_valid():
                return JsonResponse({'error': ' '.join(error for errors in form.errors.values() for error in errors)}, status=400)
            values = form.cleaned_data
        assignment, changed, deleted = save_recurrence(assignment, values, request.user, stop=stop)
        for node in changed:
            if node.code_id and node.code.code_type == ScheduleCode.DUTY and node.pilot_id:
                ensure_next_day_sniv(node, node.pilot, request.user)
        view_date = parse_month_flow_date(request.POST.get('view_date')) or assignment.schedule_date
        visible = [node for node in changed if node.schedule_date == view_date or (
            node.end_time <= node.start_time and node.schedule_date == view_date - timedelta(days=1)
        )]
        return JsonResponse({
            'ok': True, 'recurrence': serialize_recurrence(assignment.recurrence),
            'items': [build_schedule_item(node, build_timeline(), selected_date=view_date) for node in visible],
            'deleted_ids': deleted,
            'sun_events': build_current_sun_events(view_date),
            'flight_weather_rows': build_current_flight_weather_rows(view_date),
        })


@method_decorator(require_POST, name='dispatch')
class ScheduleNodeApplyView(LoginRequiredMixin, View):
    @transaction.atomic
    def post(self, request, *args, **kwargs):
        if not can_manage_unit(request.user):
            return JsonResponse({'error': 'Only admins can apply schedule node changes.'}, status=403)

        assignment = get_object_or_404(ScheduleAssignment, pk=request.POST.get('assignment_id'))
        if 'flight_airspace_id' in request.POST:
            return JsonResponse({'error': 'Group an Airspace dashboard node with the flight instead.'}, status=400)
        if 'simulator_console_operator_id' in request.POST:
            if (assignment.lane != ScheduleAssignment.SIMULATOR or is_note_assignment(assignment)
                or assignment.external_agency_id
                or (assignment.code and assignment.code.code_type != ScheduleCode.SIMULATOR)
                or set(request.POST) - {'assignment_id', 'simulator_console_operator_id', 'csrfmiddlewaretoken'}):
                return JsonResponse({'error': 'Select a simulator node to update its console operator.'}, status=400)
            raw_operator_id = request.POST['simulator_console_operator_id']
            operator = None
            if raw_operator_id:
                if raw_operator_id.isascii() and raw_operator_id.isdecimal() and len(raw_operator_id) <= 18:
                    operator = Pilot.objects.filter(pk=int(raw_operator_id), is_active=True).first()
                if operator is None or operator.pk in get_assignment_pilot_ids(assignment):
                    return JsonResponse({'error': 'Choose another pilot from this unit or CIP.'}, status=400)
            assignment.simulator_console_operator = operator
            assignment.save(update_fields=['simulator_console_operator', 'updated_at'])
            return JsonResponse({'ok': True, 'item': build_schedule_item(assignment, build_timeline())})
        if 'simulator_spins_id' in request.POST:
            if (assignment.lane != ScheduleAssignment.SIMULATOR or is_note_assignment(assignment)
                or assignment.external_agency_id
                or (assignment.code and assignment.code.code_type != ScheduleCode.SIMULATOR)
                or set(request.POST) - {'assignment_id', 'simulator_spins_id', 'csrfmiddlewaretoken'}):
                return JsonResponse({'error': 'Select a simulator node to update SPINS.'}, status=400)
            raw_spins_id = request.POST['simulator_spins_id']
            spins = None
            if raw_spins_id:
                if raw_spins_id.isascii() and raw_spins_id.isdigit() and len(raw_spins_id) <= 18:
                    spins = SimulatorSpins.objects.filter(pk=int(raw_spins_id), is_active=True).first()
                if spins is None:
                    return JsonResponse({'error': 'Selected SPINS was not found.'}, status=400)
            assignment.simulator_spins = spins
            assignment.save(update_fields=['simulator_spins', 'updated_at'])
            return JsonResponse({'ok': True, 'item': build_schedule_item(assignment, build_timeline())})
        if 'scl_configuration_id' in request.POST or 'scl_configuration_ids' in request.POST:
            scl_field = 'scl_configuration_ids' if 'scl_configuration_ids' in request.POST else 'scl_configuration_id'
            if not is_copyable_flight(assignment) or set(request.POST) - {'assignment_id', scl_field, 'csrfmiddlewaretoken'}:
                return JsonResponse({'error': 'Select a flight to update its SCL.'}, status=400)
            try:
                if scl_field == 'scl_configuration_ids':
                    configuration_ids = get_flight_scl_configuration_ids(request.POST[scl_field], [assignment])
                else:
                    configuration_id = get_flight_scl_configuration_id(request.POST[scl_field])
                    configuration_ids = [configuration_id] if configuration_id else []
            except ValueError as error:
                return JsonResponse({'error': str(error)}, status=400)
            set_flight_scl_configurations(assignment, configuration_ids)
            return JsonResponse({'ok': True, 'item': build_schedule_item(assignment, build_timeline())})
        original_group_values = get_shared_flight_values(assignment)
        if assignment.external_agency_id:
            return JsonResponse({'error': 'Use the external agency controls for agency nodes.'}, status=400)
        is_note_node = is_note_assignment(assignment)
        selected_codes = None
        if 'code_ids' in request.POST:
            if is_note_node or assignment.lane != ScheduleAssignment.FLIGHTS:
                return JsonResponse({'error': 'Multiple flight codes are only available for flight nodes.'}, status=400)
            raw_ids = request.POST.get('code_ids', '').split(',') if request.POST.get('code_ids') else []
            if len(raw_ids) > 100 or any(len(value.strip()) > 19 or not value.strip().isascii() or not value.strip().isdecimal() for value in raw_ids):
                return JsonResponse({'error': 'Select valid flight codes.'}, status=400)
            ids = {int(value.strip()) for value in raw_ids}
            existing_ids = {code.pk for code in assignment.get_assigned_codes()}
            selected_codes = list(ScheduleCode.objects.filter(
                Q(is_active=True) | Q(pk__in=existing_ids), pk__in=ids, code_type=ScheduleCode.EVENT,
            ))
            if len(selected_codes) != len(ids):
                return JsonResponse({'error': 'Select flight codes from this unit.'}, status=400)
            selected_codes.sort(key=lambda code: flight_code_sort_key(code.code))
        if not is_note_node and assignment.lane not in (ScheduleAssignment.FLIGHTS, ScheduleAssignment.SIMULATOR, ScheduleAssignment.MEETING):
            return JsonResponse({'error': 'This apply button is only for flights, simulators, and meetings.'}, status=400)

        update_fields = {'updated_at'}
        if is_note_node:
            assignment.title = NOTE_NODE_TITLE
            assignment.notes = build_note_assignment_notes(request.POST.get('notes') or '')
            update_fields.update({'title', 'notes'})

        if not is_note_node and assignment.lane in (ScheduleAssignment.FLIGHTS, ScheduleAssignment.SIMULATOR):
            if 'pilot_id' in request.POST:
                assignment.pilot = get_optional_model(Pilot, request.POST.get('pilot_id'))
                assignment.secondary_pilot = None
                update_fields.update({'pilot', 'secondary_pilot'})

            if selected_codes is not None:
                if selected_codes and assignment.code_id and assignment.code_id != selected_codes[0].pk:
                    for field, input_name in (('brief_hours_override', 'brief_hours'), ('debrief_hours_override', 'debrief_hours')):
                        if input_name not in request.POST:
                            setattr(assignment, field, original_group_values[field])
                            update_fields.add(field)
                assignment.code = selected_codes[0] if selected_codes else None
                assignment.title = ''
                update_fields.update({'code', 'title'})
            code_id = request.POST.get('code_id') if selected_codes is None else None
            if code_id:
                code = get_object_or_404(ScheduleCode, pk=code_id, is_active=True)
                if assignment.lane == ScheduleAssignment.FLIGHTS and code.code_type != ScheduleCode.EVENT:
                    return JsonResponse({'error': 'Flight nodes can only use flight event codes.'}, status=400)
                if assignment.lane == ScheduleAssignment.SIMULATOR and code.code_type != ScheduleCode.SIMULATOR:
                    return JsonResponse({'error': 'Simulator nodes can only use simulator codes.'}, status=400)
                assignment.code = code
                if assignment.lane == ScheduleAssignment.FLIGHTS:
                    selected_codes = [code]
                assignment.title = ''
                update_fields.update({'code', 'title'})

            if 'brief_hours' in request.POST:
                brief_hours = parse_decimal_hours(request.POST.get('brief_hours'))
                if request.POST.get('brief_hours', '').strip() and brief_hours is None:
                    return JsonResponse({'error': 'Brief hours must be zero or a positive number.'}, status=400)
                assignment.brief_hours_override = brief_hours
                update_fields.add('brief_hours_override')

            if 'debrief_hours' in request.POST:
                debrief_hours = parse_decimal_hours(request.POST.get('debrief_hours'))
                if request.POST.get('debrief_hours', '').strip() and debrief_hours is None:
                    return JsonResponse({'error': 'Debrief hours must be zero or a positive number.'}, status=400)
                assignment.debrief_hours_override = debrief_hours
                update_fields.add('debrief_hours_override')

            if assignment.lane == ScheduleAssignment.FLIGHTS:
                departure_airport = normalize_airport(request.POST.get('departure_airport', assignment.departure_airport))
                arrival_airport = normalize_airport(request.POST.get('arrival_airport', assignment.arrival_airport))
                if request.POST.get('departure_airport') and not departure_airport:
                    return JsonResponse({'error': 'Invalid departure airport.'}, status=400)
                if request.POST.get('arrival_airport') and not arrival_airport:
                    return JsonResponse({'error': 'Invalid arrival airport.'}, status=400)
                assignment.departure_airport = departure_airport
                assignment.arrival_airport = arrival_airport
                update_assignment_weather(assignment)
                update_fields.update({'departure_airport', 'arrival_airport', 'start_weather', 'end_weather'})

        if not is_note_node and assignment.lane == ScheduleAssignment.MEETING:
            title = (request.POST.get('title') or '').strip()
            assignment.title = title or 'One Time Meeting'
            update_fields.add('title')
            assignment.meeting_attendees = (request.POST.get('meeting_attendees') or '').strip()
            assignment.meeting_poc = (request.POST.get('meeting_poc') or '').strip()
            meeting_notes = (request.POST.get('notes') or '').strip()
            existing_notes = assignment.notes or ''
            if existing_notes.startswith(MEETING_OVERRIDE_PREFIX):
                marker = existing_notes.splitlines()[0]
                assignment.notes = '\n'.join(part for part in (marker, meeting_notes) if part)
            else:
                assignment.notes = meeting_notes
            update_fields.update({'meeting_attendees', 'meeting_poc', 'notes'})
            start_time = parse_time_value(request.POST.get('start_time'))
            end_time = parse_time_value(request.POST.get('end_time'))
            if start_time and end_time:
                start_minutes = start_time.hour * 60 + start_time.minute
                end_minutes = end_time.hour * 60 + end_time.minute
                if end_minutes <= start_minutes:
                    end_minutes += 24 * 60
                if end_minutes - start_minutes < SLOT_MINUTES:
                    return JsonResponse({'error': 'Meeting nodes must be at least 15 minutes long.'}, status=400)
                assignment.start_time = start_time
                assignment.end_time = end_time
                update_fields.update({'start_time', 'end_time'})

        shared_values = get_changed_shared_flight_values(assignment, original_group_values, update_fields)
        lead_error, assignments = save_assignment_with_group_lead_rehack(assignment, update_fields, shared_values)
        if lead_error:
            return JsonResponse({'error': lead_error}, status=400)
        if selected_codes is not None:
            assignment.additional_codes.set(selected_codes[1:])
        response = {
            'ok': True,
            'item': build_schedule_item(assignment, build_timeline()),
        }
        if len(assignments) > 1:
            response['items'] = [build_schedule_item(item, build_timeline()) for item in assignments]
        if assignment.lane == ScheduleAssignment.FLIGHTS:
            response['sun_events'] = build_current_sun_events(assignment.schedule_date)
            response['flight_weather_rows'] = build_current_flight_weather_rows(assignment.schedule_date)
        return JsonResponse(response)


@method_decorator(require_POST, name='dispatch')
class SchedulePlannedFlowUpdateView(LoginRequiredMixin, View):
    def post(self, request, *args, **kwargs):
        if not can_manage_unit(request.user):
            return JsonResponse({'error': 'Only admins can update duties and SNIVs.'}, status=403)

        assignment = get_object_or_404(ScheduleAssignment, pk=request.POST.get('assignment_id'))
        if assignment.lane not in (ScheduleAssignment.PLANNED_FLOW, ScheduleAssignment.FLIGHTS, ScheduleAssignment.SIMULATOR):
            return JsonResponse({'error': 'Only Duties, Flights, and Simulator nodes can use this control.'}, status=400)

        duty_code = get_optional_model(ScheduleCode, request.POST.get('duty_code_id'))
        update_fields = ['updated_at']
        if 'pilot_id' in request.POST:
            assignment.pilot = get_optional_model(Pilot, request.POST.get('pilot_id'))
            update_fields.append('pilot')
        if duty_code and assignment.lane == ScheduleAssignment.PLANNED_FLOW and not (
            duty_code.pk == assignment.code_id and is_sniv_assignment(assignment)
        ):
            assignment.code = duty_code
            assignment.title = duty_code.label
            assignment.notes = duty_code.notes
            update_fields.extend(['code', 'title', 'notes'])
        if 'notes' in request.POST:
            if not is_sniv_assignment(assignment):
                return JsonResponse({'error': 'Notes on this control are only for SNIV nodes.'}, status=400)
            assignment.notes = (request.POST.get('notes') or '').strip()
            update_fields.append('notes')
        assignment.save(update_fields=update_fields)
        if assignment.pilot and assignment.code and assignment.code.code_type == ScheduleCode.DUTY:
            ensure_next_day_sniv(assignment, assignment.pilot, request.user)
        return JsonResponse({'ok': True, 'item': build_schedule_item(assignment, build_timeline())})


class ScheduleConflictCheckView(LoginRequiredMixin, View):
    def get(self, request, *args, **kwargs):
        raw_date = request.GET.get('date', '')
        try:
            selected_date = datetime.strptime(raw_date, '%Y-%m-%d').date()
        except (TypeError, ValueError):
            selected_date = timezone.localdate()

        result = build_schedule_conflict_check(selected_date)
        return JsonResponse(result)


class CurrencyCheckView(LoginRequiredMixin, View):
    def get(self, request, *args, **kwargs):
        raw_date = request.GET.get('date', '')
        try:
            selected_date = datetime.strptime(raw_date, '%Y-%m-%d').date()
        except (TypeError, ValueError):
            selected_date = timezone.localdate()

        result = build_currency_check(selected_date)
        return JsonResponse(result)


SECTION_LEAD_QUALIFICATIONS = (
    Pilot.SECTION_LEAD,
    Pilot.DIVISION_LEAD,
    Pilot.LTI,
    Pilot.MISSION_COMMANDER,
    Pilot.WTI,
)
DIVISION_LEAD_QUALIFICATIONS = (
    Pilot.DIVISION_LEAD,
    Pilot.LTI,
    Pilot.MISSION_COMMANDER,
    Pilot.WTI,
)


def apply_group_lead_rehack(assignments):
    update_fields_by_id = {assignment.id: set() for assignment in assignments if assignment.id}
    flight_assignments = [
        assignment for assignment in assignments
        if assignment.lane == ScheduleAssignment.FLIGHTS and is_groupable_flight_sim_assignment(assignment)
    ]
    if not flight_assignments:
        return '', update_fields_by_id

    for assignment in flight_assignments:
        cleaned_notes = set_lead_rehack_code_in_notes(assignment.notes, '')
        if cleaned_notes != (assignment.notes or ''):
            assignment.notes = cleaned_notes
            update_fields_by_id.setdefault(assignment.id, set()).add('notes')

    aircraft_count = len(flight_assignments)
    if aircraft_count > 4:
        return 'A grouped flight cannot have more than four aircraft under one lead.', {}
    if aircraft_count < 2:
        return '', update_fields_by_id

    assigned_pilot_ids = get_distinct_group_pilot_ids(flight_assignments)
    if len(assigned_pilot_ids) < aircraft_count:
        return '', update_fields_by_id

    rehack_code, required_label, eligible_qualifications = get_group_lead_requirement(aircraft_count)
    leader_assignment = find_best_group_lead_assignment(flight_assignments, eligible_qualifications)
    if not leader_assignment:
        return (
            f'A {aircraft_count}-aircraft flight needs at least one {required_label} '
            f'or higher qualification before it can be grouped.'
        ), {}

    source_code = leader_assignment.code or next(
        (
            assignment.code for assignment in flight_assignments
            if assignment.code and assignment.code.code_type == ScheduleCode.EVENT
        ),
        None,
    )
    if source_code and leader_assignment.code_id != source_code.id:
        leader_assignment.code = source_code
        leader_assignment.title = ''
        update_fields_by_id.setdefault(leader_assignment.id, set()).update({'code', 'title'})

    lead_notes = set_lead_rehack_code_in_notes(leader_assignment.notes, rehack_code)
    if lead_notes != (leader_assignment.notes or ''):
        leader_assignment.notes = lead_notes
        update_fields_by_id.setdefault(leader_assignment.id, set()).add('notes')

    return '', update_fields_by_id


def get_distinct_group_pilot_ids(assignments):
    pilot_ids = []
    for assignment in assignments:
        for pilot in (assignment.pilot, assignment.secondary_pilot):
            if pilot and pilot.id not in pilot_ids:
                pilot_ids.append(pilot.id)
    return pilot_ids


def get_group_lead_requirement(aircraft_count):
    if aircraft_count == 2:
        return SECTION_LEAD_REHACK_CODE, 'Section Lead', SECTION_LEAD_QUALIFICATIONS
    return DIVISION_LEAD_REHACK_CODE, 'Division Lead', DIVISION_LEAD_QUALIFICATIONS


def find_best_group_lead_assignment(assignments, eligible_qualifications):
    candidates = []
    for assignment in assignments:
        for pilot in (assignment.pilot, assignment.secondary_pilot):
            if not pilot or pilot.qualification_key not in eligible_qualifications:
                continue
            candidates.append((pilot.qualification_rank, assignment.start_time, assignment.id, assignment))
    if not candidates:
        return None
    return sorted(candidates, key=lambda item: (-item[0], item[1], item[2]))[0][3]


def get_shared_flight_values(assignment):
    return {
        'brief_hours_override': get_assignment_hours_value(assignment, 'brief_hours'),
        'debrief_hours_override': get_assignment_hours_value(assignment, 'debrief_hours'),
        'departure_airport': assignment.departure_airport,
        'arrival_airport': assignment.arrival_airport,
    }


def get_changed_shared_flight_values(assignment, previous_values, update_fields):
    return {
        field: value for field, value in get_shared_flight_values(assignment).items()
        if field in update_fields and value != previous_values[field]
    }


def get_flight_group_assignments(assignment):
    if not assignment.group_key or not is_flight_event_assignment(assignment):
        return [assignment]
    peers = ScheduleAssignment.objects.select_for_update().select_related(
        'pilot', 'secondary_pilot', 'code',
    ).filter(group_key=assignment.group_key, lane=ScheduleAssignment.FLIGHTS).exclude(pk=assignment.pk)
    return [peer for peer in peers if is_flight_event_assignment(peer)] + [assignment]


def save_flight_group_fields(assignment, assignments, update_fields, shared_values, extra_fields=None):
    for grouped_assignment in assignments:
        fields = set((extra_fields or {}).get(grouped_assignment.id, set()))
        if grouped_assignment.pk == assignment.pk:
            fields.update(update_fields)
        else:
            for field, value in shared_values.items():
                if getattr(grouped_assignment, field) != value:
                    setattr(grouped_assignment, field, value)
                    fields.add(field)
            if fields.intersection({'departure_airport', 'arrival_airport'}):
                update_assignment_weather(grouped_assignment)
                fields.update({'start_weather', 'end_weather'})
        if fields:
            fields.add('updated_at')
            grouped_assignment.save(update_fields=list(fields))


@transaction.atomic
def save_assignment_with_group_lead_rehack(assignment, update_fields, shared_values=None):
    update_fields = set(update_fields or [])
    grouped_assignments = get_flight_group_assignments(assignment)
    lead_update_fields = {}
    if assignment.group_key and is_flight_event_assignment(assignment):
        lead_error, lead_update_fields = apply_group_lead_rehack(grouped_assignments)
        if lead_error:
            return lead_error, []
    save_flight_group_fields(assignment, grouped_assignments, update_fields, shared_values or {}, lead_update_fields)
    return '', grouped_assignments


def get_flight_scl_configuration_id(raw):
    if raw == '':
        return None
    if raw.isascii() and raw.isdecimal() and len(raw) <= 18:
        configuration = SCLConfiguration.objects.filter(pk=int(raw), is_active=True).first()
        if configuration:
            return configuration.pk
    raise ValueError('Choose a saved SCL configuration from this unit.')


def get_flight_scl_configuration_ids(raw, assignments):
    if raw == '':
        return []
    parts = raw.split(',')
    if len(parts) > 500 or any(not value.isascii() or not value.isdecimal() or len(value) > 18 for value in parts):
        raise ValueError('Choose saved SCL configurations from this unit.')
    ids = {int(value) for value in parts}
    configurations = list(SCLConfiguration.objects.filter(pk__in=ids))
    retained = set.intersection(*({configuration.pk for configuration in assignment.get_assigned_scls()} for assignment in assignments))
    if len(configurations) != len(ids) or any(not configuration.is_active and configuration.pk not in retained for configuration in configurations):
        raise ValueError('Choose saved SCL configurations from this unit.')
    return [configuration.pk for configuration in configurations]


def set_flight_scl_configurations(assignment, configuration_ids):
    assignment.scl_configuration_id = configuration_ids[0] if configuration_ids else None
    assignment.save(update_fields=['scl_configuration_id', 'updated_at'])
    assignment.additional_scl_configurations.set(configuration_ids[1:])


@method_decorator(require_POST, name='dispatch')
class ScheduleFlightBulkUpdateView(LoginRequiredMixin, View):
    @transaction.atomic
    def post(self, request):
        if not can_manage_unit(request.user):
            return JsonResponse({'error': 'Approved unit admin access is required.'}, status=403)
        raw_ids = [value.strip() for value in request.POST.get('assignment_ids', '').split(',')]
        if not 1 <= len(raw_ids) <= 500 or any(not value.isascii() or not value.isdecimal() or len(value) > 18 for value in raw_ids):
            return JsonResponse({'error': 'Select valid flight nodes.'}, status=400)
        ids = {int(value) for value in raw_ids}
        try:
            day = parse_date(request.POST.get('date', ''))
        except ValueError:
            day = None
        assignments = list(ScheduleAssignment.objects.select_for_update().select_related('code', 'pilot', 'secondary_pilot').filter(pk__in=ids))
        if not day or len(assignments) != len(ids) or any(not is_copyable_flight(item) or item.schedule_date != day for item in assignments):
            return JsonResponse({'error': 'Select only flights from this unit and day.'}, status=400)
        fields = {'code_id', 'brief_hours', 'debrief_hours', 'departure_airport', 'arrival_airport', 'scl_configuration_id', 'scl_configuration_ids'}
        changed = fields.intersection(request.POST)
        if not changed or set(request.POST) - fields - {'assignment_ids', 'date'}:
            return JsonResponse({'error': 'Choose a flight field to update.'}, status=400)
        values = {}
        configuration_ids = None
        if 'scl_configuration_ids' in changed:
            if 'scl_configuration_id' in changed:
                return JsonResponse({'error': 'Choose one SCL selection field.'}, status=400)
            try:
                configuration_ids = get_flight_scl_configuration_ids(request.POST['scl_configuration_ids'], assignments)
            except ValueError as error:
                return JsonResponse({'error': str(error)}, status=400)
        if 'scl_configuration_id' in changed:
            try:
                values['scl_configuration_id'] = get_flight_scl_configuration_id(request.POST['scl_configuration_id'])
            except ValueError as error:
                return JsonResponse({'error': str(error)}, status=400)
        code = None
        if 'code_id' in changed:
            raw = request.POST['code_id']
            code = ScheduleCode.objects.filter(pk=int(raw), is_active=True, code_type=ScheduleCode.EVENT).first() if raw.isascii() and raw.isdecimal() and len(raw) <= 18 else None
            if not code:
                return JsonResponse({'error': 'Choose an active flight code from this unit.'}, status=400)
        for field in ('brief_hours', 'debrief_hours'):
            if field not in changed:
                continue
            raw = request.POST[field].strip()
            try:
                hours = Decimal(raw) if raw else None
                if hours is not None and (not hours.is_finite() or hours < 0 or hours > Decimal('999.9')):
                    raise ValueError
                values[field + '_override'] = hours.quantize(Decimal('0.1')) if hours is not None else None
            except (InvalidOperation, ValueError):
                return JsonResponse({'error': 'Enter valid, nonnegative brief and debrief hours.'}, status=400)
        for field in ('departure_airport', 'arrival_airport'):
            if field in changed:
                raw = request.POST[field].strip()
                values[field] = normalize_airport(raw)
                if raw and not values[field]:
                    return JsonResponse({'error': 'Choose a valid departure or landing location.'}, status=400)
        for assignment in assignments:
            updates = set(values)
            if code:
                for field in ('brief_hours', 'debrief_hours'):
                    override = field + '_override'
                    if override not in values:
                        setattr(assignment, override, None)
                        updates.add(override)
                assignment.code = code
                assignment.title = ''
                updates.update({'code', 'title'})
            airport_changed = any(field in values and getattr(assignment, field) != values[field]
                                  for field in ('departure_airport', 'arrival_airport'))
            for field, value in values.items():
                setattr(assignment, field, value)
            if airport_changed:
                update_assignment_weather(assignment)
                updates.update({'start_weather', 'end_weather'})
            assignment.save(update_fields=[*updates, 'updated_at'])
            if configuration_ids is not None:
                set_flight_scl_configurations(assignment, configuration_ids)
            elif 'scl_configuration_id' in changed:
                assignment.additional_scl_configurations.clear()
            if code:
                assignment.additional_codes.clear()
        return JsonResponse({'ok': True, 'items': [build_schedule_item(item, build_timeline()) for item in assignments],
                             'sun_events': build_current_sun_events(day),
                             'flight_weather_rows': build_current_flight_weather_rows(day)})


@method_decorator(require_POST, name='dispatch')
class ScheduleGroupSelectedView(LoginRequiredMixin, View):
    @transaction.atomic
    def post(self, request, *args, **kwargs):
        if not can_manage_unit(request.user):
            return JsonResponse({'error': 'Only admins can group schedule nodes.'}, status=403)

        assignments = get_selected_assignments(request)
        raw_ids = request.POST.get('assignment_ids', '').split(',')
        if any(not value.strip().isascii() or not value.strip().isdecimal() or len(value.strip()) > 18 for value in raw_ids) or len(assignments) != len({int(value.strip()) for value in raw_ids}):
            return JsonResponse({'error': 'Select nodes from this unit.'}, status=400)
        if len(assignments) < 2:
            return JsonResponse({'error': 'Select at least two schedule nodes to group.'}, status=400)
        if any(not (is_groupable_flight_sim_assignment(assignment) or is_airspace_schedule_assignment(assignment) or is_flight_note_assignment(assignment)) for assignment in assignments):
            return JsonResponse({'error': 'Select flights, flight notes, airspace, or simulator events.'}, status=400)

        group_keys = {item.group_key for item in assignments if item.group_key}
        peers = list(ScheduleAssignment.objects.select_for_update().select_related('code', 'pilot', 'secondary_pilot')
                     .filter(group_key__in=group_keys)) if group_keys else []
        if any(is_airspace_schedule_assignment(item) or is_flight_note_assignment(item) for item in assignments + peers):
            members = {item.pk: item for item in peers}
            members.update({item.pk: item for item in assignments})
            members = list(members.values())
            flights = [item for item in members if is_copyable_flight(item)]
            if not flights or any(item.schedule_date != flights[0].schedule_date for item in members):
                return JsonResponse({'error': 'Select flights and their notes or airspace from the same day.'}, status=400)
            if any(not (is_copyable_flight(item) or is_airspace_schedule_assignment(item) or is_flight_note_assignment(item) or
                        (item.group_key in group_keys and item.code and item.code.code_type == ScheduleCode.MX)) for item in members):
                return JsonResponse({'error': 'Airspace and flight notes can only be grouped with flights.'}, status=400)
            lead_error, lead_updates = apply_group_lead_rehack(flights)
            if lead_error:
                return JsonResponse({'error': lead_error}, status=400)
            flights.sort(key=lambda item: (item.group_order, item.id))
            group_key = next((item.group_key for item in flights if item.group_key), str(uuid.uuid4()))
            ordered = flights + sorted([item for item in members if item not in flights], key=lambda item: (item.group_order, item.id))
            for index, item in enumerate(ordered):
                item.group_key, item.group_label, item.group_display, item.group_order = group_key, '', ScheduleAssignment.STACKED, index
                item.save(update_fields=['group_key', 'group_label', 'group_display', 'group_order', 'updated_at', *lead_updates.get(item.pk, set())])
            return JsonResponse({'ok': True, 'items': [build_schedule_item(item, build_timeline()) for item in ordered]})

        first = assignments[0]
        if any(assignment.schedule_date != first.schedule_date or assignment.lane != first.lane for assignment in assignments):
            return JsonResponse({'error': 'Grouped nodes must be on the same day and in the same schedule section.'}, status=400)

        group_key = first.group_key or str(uuid.uuid4())
        group_label = ''
        start_time = min(assignments, key=lambda item: item.start_time).start_time
        end_time = max(assignments, key=lambda item: get_assignment_datetimes(item)[1]).end_time
        primary_assignments = [
            assignment for assignment in assignments
            if not (assignment.code and assignment.code.code_type == ScheduleCode.MX)
        ]
        primary_end_dt = None
        if primary_assignments:
            primary_end_dt = max(get_assignment_datetimes(assignment)[1] for assignment in primary_assignments)
        ordered = sorted(assignments, key=lambda item: (item.group_order, item.vertical_row, item.start_time, item.id))
        lead_error, lead_update_fields = apply_group_lead_rehack(ordered)
        if lead_error:
            return JsonResponse({'error': lead_error}, status=400)
        for index, assignment in enumerate(ordered):
            assignment.group_key = group_key
            assignment.group_label = group_label
            assignment.group_display = ScheduleAssignment.STACKED
            assignment.group_order = index
            if assignment.code and assignment.code.code_type == ScheduleCode.MX and primary_end_dt:
                mx_end_dt = primary_end_dt + get_code_default_duration(assignment.code, 60)
                assignment.start_time = primary_end_dt.time()
                assignment.end_time = mx_end_dt.time()
            else:
                assignment.start_time = start_time
                assignment.end_time = end_time
            update_fields = {
                'group_key',
                'group_label',
                'group_display',
                'group_order',
                'start_time',
                'end_time',
                'updated_at',
            }
            update_fields.update(lead_update_fields.get(assignment.id, set()))
            assignment.save(update_fields=list(update_fields))

        return JsonResponse({
            'ok': True,
            'items': [build_schedule_item(assignment, build_timeline()) for assignment in ordered],
        })


@method_decorator(require_POST, name='dispatch')
class ScheduleUngroupSelectedView(LoginRequiredMixin, View):
    def post(self, request, *args, **kwargs):
        if not can_manage_unit(request.user):
            return JsonResponse({'error': 'Only admins can ungroup schedule nodes.'}, status=403)

        selected_assignments = get_selected_assignments(request)
        if not selected_assignments:
            return JsonResponse({'error': 'Select at least one grouped schedule node to ungroup.'}, status=400)
        if any(not (is_groupable_flight_sim_assignment(assignment) or is_airspace_schedule_assignment(assignment) or is_flight_note_assignment(assignment)) for assignment in selected_assignments):
            return JsonResponse({'error': 'Select grouped flights, flight notes, airspace, or simulators.'}, status=400)

        group_keys = [assignment.group_key for assignment in selected_assignments if assignment.group_key]
        assignments = list(selected_assignments)
        if group_keys:
            grouped_assignments = ScheduleAssignment.objects.select_related(
                'pilot',
                'secondary_pilot',
                'code',
                'airspace_subselection',
                'external_agency',
                'external_status',
            ).filter(group_key__in=group_keys)
            assignments_by_id = {assignment.id: assignment for assignment in assignments}
            assignments_by_id.update({assignment.id: assignment for assignment in grouped_assignments})
            assignments = list(assignments_by_id.values())

        for assignment in assignments:
            assignment.group_key = ''
            assignment.group_label = ''
            assignment.group_display = ScheduleAssignment.STACKED
            assignment.group_order = 0
            cleaned_notes = set_lead_rehack_code_in_notes(assignment.notes, '')
            update_fields = {'group_key', 'group_label', 'group_display', 'group_order', 'updated_at'}
            if cleaned_notes != (assignment.notes or ''):
                assignment.notes = cleaned_notes
                update_fields.add('notes')
            assignment.save(update_fields=list(update_fields))

        return JsonResponse({
            'ok': True,
            'items': [build_schedule_item(assignment, build_timeline()) for assignment in assignments],
        })


@method_decorator(require_POST, name='dispatch')
class ScheduleNodeDeleteView(LoginRequiredMixin, View):
    def post(self, request, *args, **kwargs):
        if not can_manage_unit(request.user):
            return JsonResponse({'error': 'Only admins can delete schedule nodes.'}, status=403)

        assignment = get_object_or_404(ScheduleAssignment, pk=request.POST.get('assignment_id'))
        deleted_id = assignment.id
        schedule_date = assignment.schedule_date
        refresh_airport_bars = assignment.lane == ScheduleAssignment.FLIGHTS and bool(assignment.departure_airport or assignment.arrival_airport)
        assignment.delete()
        response = {'ok': True, 'deleted_id': deleted_id}
        if refresh_airport_bars:
            response['sun_events'] = build_current_sun_events(schedule_date)
            response['flight_weather_rows'] = build_current_flight_weather_rows(schedule_date)
        return JsonResponse(response)


@method_decorator(require_POST, name='dispatch')
class ScheduleOverlaySelectedView(LoginRequiredMixin, View):
    def post(self, request, *args, **kwargs):
        if not can_manage_unit(request.user):
            return JsonResponse({'error': 'Only admins can overlay schedule nodes.'}, status=403)

        assignments = get_selected_assignments(request)
        if len(assignments) < 2:
            return JsonResponse({'error': 'Select at least two schedule nodes to overlay.'}, status=400)

        first = assignments[0]
        group_key = first.group_key or str(uuid.uuid4())
        group_label = (request.POST.get('group_label') or first.group_label or '').strip()
        if any(assignment.schedule_date != first.schedule_date or assignment.lane != first.lane for assignment in assignments):
            return JsonResponse({'error': 'Overlayed nodes must be on the same day and in the same schedule section.'}, status=400)

        for index, assignment in enumerate(sorted(assignments, key=lambda item: (item.group_order, item.vertical_row, item.start_time, item.id))):
            assignment.group_key = group_key
            assignment.group_label = group_label
            assignment.group_display = ScheduleAssignment.OVERLAY
            assignment.group_order = index
            assignment.start_time = first.start_time
            assignment.end_time = first.end_time
            assignment.save(update_fields=['group_key', 'group_label', 'group_display', 'group_order', 'start_time', 'end_time', 'updated_at'])

        return JsonResponse({
            'ok': True,
            'items': [build_schedule_item(assignment, build_timeline()) for assignment in assignments],
        })


def get_selected_assignments(request):
    raw_ids = request.POST.get('assignment_ids', '')
    ids = []
    for raw_id in raw_ids.split(','):
        raw_id = raw_id.strip()
        if raw_id.isdigit():
            ids.append(int(raw_id))
    return list(ScheduleAssignment.objects.select_related('pilot', 'secondary_pilot', 'code').filter(id__in=ids))


FLIGHT_CLIPBOARD_SALT = 'events.flight-clipboard.v1'
FLIGHT_CLIPBOARD_FIELDS = (
    'lane', 'pilot', 'secondary_pilot', 'code', 'scl_configuration', 'airspace_subselection',
    'airspace_status', 'departure_airport', 'arrival_airport', 'group_key',
    'group_label', 'group_display', 'group_order', 'vertical_row',
    'display_height_rows', 'brief_hours_override', 'debrief_hours_override',
    'start_weather', 'end_weather', 'title', 'notes',
)


def is_copyable_flight(assignment):
    return (
        assignment.lane == ScheduleAssignment.FLIGHTS
        and not assignment.external_agency_id
        and not is_note_assignment(assignment)
        and (not assignment.code_id or assignment.code.code_type == ScheduleCode.EVENT)
    )


@method_decorator(require_POST, name='dispatch')
class ScheduleFlightCopyView(LoginRequiredMixin, View):
    def post(self, request, *args, **kwargs):
        if not can_manage_unit(request.user):
            return JsonResponse({'error': 'Only unit admins can copy flights.'}, status=403)
        raw_ids = request.POST.get('assignment_ids', '').split(',')
        if not 1 <= len(raw_ids) <= 100 or any(not value.strip().isdigit() for value in raw_ids):
            return JsonResponse({'error': 'Select flights to copy.'}, status=400)
        ids = {int(value) for value in raw_ids}
        selected = get_selected_assignments(request)
        if len(selected) != len(ids) or any(not is_copyable_flight(item) for item in selected):
            return JsonResponse({'error': 'Select only flights from this unit.'}, status=400)
        first = selected[0]
        if any(item.schedule_date != first.schedule_date for item in selected):
            return JsonResponse({'error': 'Select flights from one day.'}, status=400)
        assignments = {item.pk: item for item in selected}
        group_keys = {item.group_key for item in selected if item.group_key}
        if group_keys:
            for item in ScheduleAssignment.objects.select_related('code').filter(group_key__in=group_keys):
                attached_mx = (
                    item.code_id and item.code.code_type == ScheduleCode.MX
                    and item.lane in (ScheduleAssignment.MAINTENANCE, ScheduleAssignment.FLIGHTS)
                    and not item.external_agency_id
                )
                if is_copyable_flight(item) or attached_mx or is_airspace_schedule_assignment(item) or is_flight_note_assignment(item):
                    assignments[item.pk] = item
        if len(assignments) > 100:
            return JsonResponse({'error': 'Copy up to 100 nodes at a time.'}, status=400)
        anchor = min(get_assignment_datetimes(item)[0] for item in selected)
        rows = []
        for item in sorted(assignments.values(), key=lambda item: (item.schedule_date, item.start_time, item.pk)):
            values = {}
            for name in FLIGHT_CLIPBOARD_FIELDS:
                field = ScheduleAssignment._meta.get_field(name)
                value = field.value_from_object(item)
                values[name] = str(value) if isinstance(value, Decimal) else value
            start, end = get_assignment_datetimes(item)
            rows.append({
                'values': values,
                'offset_seconds': int((start - anchor).total_seconds()),
                'duration_seconds': int((end - start).total_seconds()),
                'airspace_options': list(item.airspace_subselections.values_list('pk', flat=True)),
                'additional_codes': list(item.additional_codes.values_list('pk', flat=True)),
                'additional_scls': list(item.additional_scl_configurations.values_list('pk', flat=True)),
            })
        count = sum(is_copyable_flight(item) for item in assignments.values())
        token = signing.dumps({
            'unit': current_unit().slug, 'user_id': request.user.pk, 'rows': rows,
        }, salt=FLIGHT_CLIPBOARD_SALT, compress=True)
        return JsonResponse({'token': token, 'count': count, 'time': anchor.strftime('%H:%M')})


@method_decorator(require_POST, name='dispatch')
class ScheduleFlightPasteView(LoginRequiredMixin, View):
    def post(self, request, *args, **kwargs):
        if not can_manage_unit(request.user):
            return JsonResponse({'error': 'Only unit admins can paste flights.'}, status=403)
        try:
            clipboard = signing.loads(
                request.POST.get('token', ''), salt=FLIGHT_CLIPBOARD_SALT, max_age=86400,
            )
        except signing.BadSignature:
            return JsonResponse({'error': 'Copy the flights again before pasting.'}, status=400)
        if clipboard['unit'] != current_unit().slug or clipboard['user_id'] != request.user.pk:
            return JsonResponse({'error': 'Copy flights from this unit before pasting.'}, status=403)
        for row in clipboard['rows']:
            row['values'].pop('flight_airspace', None)
        try:
            target = datetime.strptime(
                f"{request.POST.get('date', '')} {request.POST.get('time', '')}", '%Y-%m-%d %H:%M',
            )
        except ValueError:
            return JsonResponse({'error': 'Enter a valid date and time.'}, status=400)
        # Validate references again: roster entries may have been removed since copying.
        for name in FLIGHT_CLIPBOARD_FIELDS:
            field = ScheduleAssignment._meta.get_field(name)
            if not field.is_relation:
                continue
            ids = {row['values'].get(name) for row in clipboard['rows'] if row['values'].get(name) is not None}
            if field.related_model.objects.filter(pk__in=ids).count() != len(ids):
                return JsonResponse({'error': 'A copied roster entry was removed. Copy the flights again.'}, status=400)
        option_ids = {pk for row in clipboard['rows'] for pk in row['airspace_options']}
        if AirspaceSubSelection.objects.filter(pk__in=option_ids).count() != len(option_ids):
            return JsonResponse({'error': 'A copied airspace option was removed. Copy the flights again.'}, status=400)
        additional_ids = {pk for row in clipboard['rows'] for pk in row.get('additional_codes', [])}
        if ScheduleCode.objects.filter(pk__in=additional_ids, code_type=ScheduleCode.EVENT).count() != len(additional_ids):
            return JsonResponse({'error': 'A copied flight code was removed. Copy the flights again.'}, status=400)
        additional_scl_ids = {pk for row in clipboard['rows'] for pk in row.get('additional_scls', [])}
        if SCLConfiguration.objects.filter(pk__in=additional_scl_ids).count() != len(additional_scl_ids):
            return JsonResponse({'error': 'A copied SCL was removed. Copy the flights again.'}, status=400)
        groups = {}
        copies = []
        try:
            with transaction.atomic():
                for row in clipboard['rows']:
                    values = {}
                    for name, value in row['values'].items():
                        field = ScheduleAssignment._meta.get_field(name)
                        values[field.attname] = field.to_python(value)
                    old_group = values['group_key']
                    values['group_key'] = groups.setdefault(old_group, str(uuid.uuid4())) if old_group else ''
                    start = target + timedelta(seconds=row['offset_seconds'])
                    end = start + timedelta(seconds=row['duration_seconds'])
                    item = ScheduleAssignment.objects.create(
                        **values, schedule_date=start.date(), start_time=start.time(),
                        end_time=end.time(), created_by=request.user,
                    )
                    item.airspace_subselections.set(row['airspace_options'])
                    item.additional_codes.set(row.get('additional_codes', []))
                    item.additional_scl_configurations.set(row.get('additional_scls', []))
                    copies.append(item)
                timeline = build_timeline()
                items = [dict(build_schedule_item(item, timeline), schedule_date=item.schedule_date.isoformat()) for item in copies]
        except (IntegrityError, OverflowError):
            return JsonResponse({'error': 'The flights could not be pasted. Copy them again.'}, status=400)
        return JsonResponse({
            'ok': True, 'items': items,
            'url': f'{reverse("events:home")}?week={target.date().isoformat()}',
        })


def is_groupable_flight_sim_assignment(assignment):
    return (
        assignment.lane in (ScheduleAssignment.FLIGHTS, ScheduleAssignment.SIMULATOR)
        and not is_note_assignment(assignment)
        and not assignment.external_agency_id
        and not (assignment.code and assignment.code.code_type == ScheduleCode.MX)
    )


def is_flight_note_assignment(assignment):
    return assignment.lane == ScheduleAssignment.FLIGHTS and is_note_assignment(assignment) and not assignment.external_agency_id


def is_airspace_schedule_assignment(assignment):
    return (assignment.lane == ScheduleAssignment.AIRSPACE and not is_note_assignment(assignment)
            and not assignment.external_agency_id and assignment.code_id
            and assignment.code.code_type == ScheduleCode.AIRSPACE)


class CrewDayRestCheckView(LoginRequiredMixin, View):
    def get(self, request, *args, **kwargs):
        raw_date = request.GET.get('date', '')
        try:
            selected_date = datetime.strptime(raw_date, '%Y-%m-%d').date()
        except (TypeError, ValueError):
            selected_date = timezone.localdate()

        result = build_crew_day_rest_check(selected_date)
        return JsonResponse(result)


def create_assignment_from_node(node_type, node_id, target_date, target_time, vertical_row, lane, user):
    duration = timedelta(hours=1)
    assignment = ScheduleAssignment(
        schedule_date=target_date,
        lane=lane,
        start_time=target_time,
        vertical_row=vertical_row,
        created_by=user,
    )

    if node_type == 'pilot':
        pilot = get_object_or_404(Pilot, pk=node_id, is_active=True)
        assignment.pilot = pilot
        assignment.title = ''
        duration = timedelta(hours=1, minutes=30)
    elif node_type == 'flight_event':
        assignment.title = 'Flight'
        assignment.lane = ScheduleAssignment.FLIGHTS
        duration = timedelta(hours=1, minutes=30)
    elif node_type == 'sim_event':
        assignment.title = 'Simulator'
        assignment.lane = ScheduleAssignment.SIMULATOR
        duration = timedelta(hours=1, minutes=30)
    elif node_type == 'code':
        code = get_object_or_404(ScheduleCode, pk=node_id, is_active=True)
        assignment.code = code
        assignment.title = code.label if code.code_type in (ScheduleCode.DUTY, ScheduleCode.MX, *S_SHOP_CODE_TYPE_VALUES) else code.code
        if code.code_type in (ScheduleCode.DUTY, ScheduleCode.MX, *S_SHOP_CODE_TYPE_VALUES):
            assignment.notes = code.notes
        if code.code_type == ScheduleCode.SIMULATOR:
            assignment.lane = ScheduleAssignment.SIMULATOR
            duration = get_code_default_duration(code, 60)
        elif code.code_type == ScheduleCode.AIRSPACE:
            assignment.lane = ScheduleAssignment.AIRSPACE
            duration = get_code_default_duration(code, 60)
        elif code.code_type == ScheduleCode.DUTY:
            assignment.lane = ScheduleAssignment.PLANNED_FLOW
            duration = get_code_default_duration(code, 60)
            if code.default_start_time:
                assignment.start_time = code.default_start_time
                target_time = code.default_start_time
        elif code.code_type == ScheduleCode.SNIV:
            assignment.lane = ScheduleAssignment.PLANNED_FLOW
            duration = get_code_default_duration(code, 60)
        elif code.code_type == ScheduleCode.MX:
            assignment.lane = ScheduleAssignment.MAINTENANCE
            duration = get_code_default_duration(code, 60)
        elif code.code_type == ScheduleCode.NOTE:
            assignment.lane = code.note_lane
            assignment.title = code.label
            assignment.notes = build_note_assignment_notes(code.notes)
            duration = get_code_default_duration(code, 60)
        elif code.code_type in S_SHOP_CODE_TYPE_VALUES:
            assignment.lane = get_s_shop_lane_for_code_type(code.code_type) or lane
            duration = get_code_default_duration(code, 60)
        else:
            duration = get_code_default_duration(code, 30)
    elif node_type == 'sniv':
        assignment.title = 'SNIV'
        assignment.lane = ScheduleAssignment.PLANNED_FLOW
        duration = timedelta(hours=1)
    elif node_type == 'one_time_meeting':
        assignment.title = 'One Time Meeting'
        assignment.lane = ScheduleAssignment.MEETING
        duration = timedelta(hours=1)
    elif node_type == 'meeting':
        meeting = get_object_or_404(DefaultMeeting, pk=node_id, is_active=True)
        assignment.title = meeting.title
        assignment.lane = ScheduleAssignment.MEETING
        assignment.meeting_attendees = meeting.attendees
        assignment.meeting_poc = meeting.poc
        assignment.notes = f'{MEETING_OVERRIDE_PREFIX}{meeting.id}'
        duration = datetime.combine(target_date, meeting.end_time) - datetime.combine(target_date, meeting.start_time)
        if duration <= timedelta(0):
            duration += timedelta(days=1)
    elif node_type == 'roster_event':
        roster_event = get_object_or_404(RosterEvent, pk=node_id, is_active=True)
        assignment.title = roster_event.title
        assignment.lane = ScheduleAssignment.ROSTER
        member_names = [
            member.display_name
            for member in roster_event.members.select_related('personnel', 'pilot').all()
            if member.display_name != 'No Personnel'
        ]
        roster_details = []
        if roster_event.description:
            roster_details.append(roster_event.description)
        if member_names:
            roster_details.append('Members: ' + ', '.join(member_names))
        assignment.notes = '\n'.join([f'{ROSTER_EVENT_ASSIGNMENT_PREFIX}{roster_event.id}', *roster_details])
        duration = get_roster_event_default_duration(roster_event)
    elif node_type == 'external_agency':
        agency = get_object_or_404(ExternalAgency, pk=node_id, is_active=True)
        assignment.external_agency = agency
        assignment.external_status = get_default_external_agency_status()
        assignment.title = agency.name
        assignment.lane = get_external_agency_schedule_lane(agency)
        duration = timedelta(hours=1)
    elif node_type == 'notes':
        assignment.title = NOTE_NODE_TITLE
        assignment.lane = lane
        assignment.notes = build_note_assignment_notes()
        duration = timedelta(hours=1)
    else:
        assignment.title = 'Schedule Node'

    assignment.end_time = (datetime.combine(target_date, target_time) + duration).time()
    assignment.save()
    return assignment


def get_roster_event_default_duration(roster_event):
    if roster_event.start_time and roster_event.end_time:
        start_dt = timezone.localtime(roster_event.start_time) if timezone.is_aware(roster_event.start_time) else roster_event.start_time
        end_dt = timezone.localtime(roster_event.end_time) if timezone.is_aware(roster_event.end_time) else roster_event.end_time
        duration = end_dt - start_dt
        if duration >= timedelta(minutes=SLOT_MINUTES):
            return duration
    return timedelta(hours=1)


def get_code_default_duration(code, fallback_minutes):
    minutes = getattr(code, 'default_duration_minutes', None) or fallback_minutes
    return timedelta(minutes=max(15, minutes))


def create_brief_debrief_nodes(assignment, user):
    # Brief and debrief are now visual caps on flight/simulator nodes instead of separate rows.
    if assignment.lane not in (ScheduleAssignment.FLIGHTS, ScheduleAssignment.SIMULATOR):
        return []
    if assignment.code and assignment.code.code_type == ScheduleCode.MX:
        return []
    return []
    if (assignment.title or '').upper() in ('BRIEF', 'DEBRIEF'):
        return []

    group_key = assignment.group_key or str(uuid.uuid4())
    if not assignment.group_key:
        assignment.group_key = group_key
        assignment.group_label = assignment.group_label or assignment.display_title
        assignment.save(update_fields=['group_key', 'group_label', 'updated_at'])

    start_dt, end_dt = get_assignment_datetimes(assignment)
    brief_start = start_dt - timedelta(minutes=BRIEF_DURATION_MINUTES)
    debrief_end = end_dt + timedelta(minutes=DEBRIEF_DURATION_MINUTES)
    nodes = []
    for title, start, end, order in (
        ('Brief', brief_start, start_dt, 0),
        ('Debrief', end_dt, debrief_end, 2),
    ):
        node = ScheduleAssignment.objects.create(
            schedule_date=start.date(),
            lane=assignment.lane,
            start_time=start.time(),
            end_time=end.time(),
            pilot=assignment.pilot,
            secondary_pilot=assignment.secondary_pilot,
            title=title,
            notes=f'Auto {title.lower()} for {assignment.display_title}',
            group_key=group_key,
            group_label=assignment.group_label,
            group_order=order,
            created_by=user,
        )
        nodes.append(node)
    return nodes


def ensure_next_day_sniv(assignment, pilot, user):
    next_date = assignment.schedule_date + timedelta(days=1)
    existing = ScheduleAssignment.objects.filter(
        schedule_date=next_date,
        lane=ScheduleAssignment.PLANNED_FLOW,
        pilot=pilot,
    ).filter(Q(title__iexact='SNIV') | Q(code__code_type=ScheduleCode.SNIV)).exists()
    if existing:
        return None

    sniv_code = ScheduleCode.objects.filter(code_type=ScheduleCode.SNIV, is_active=True).first()
    return ScheduleAssignment.objects.create(
        schedule_date=next_date,
        lane=ScheduleAssignment.PLANNED_FLOW,
        start_time=time(8, 0),
        end_time=time(16, 30),
        pilot=pilot,
        code=sniv_code,
        title=sniv_code.code if sniv_code else 'SNIV',
        notes='Auto SNIV after duty.',
        created_by=user,
    )


def get_optional_model(model, raw_pk):
    if not raw_pk:
        return None
    try:
        return model.objects.get(pk=raw_pk)
    except (model.DoesNotExist, TypeError, ValueError):
        return None


def assignment_has_pilot(assignment):
    return bool(assignment.pilot_id or assignment.secondary_pilot_id)


def get_meeting_pilot_id(person):
    key = str(person.get('key', ''))
    if not key.startswith('pilot:'):
        return None
    raw_id = key.split(':', 1)[1]
    return int(raw_id) if raw_id.isdigit() else None


def add_crew_interval(intervals_by_pilot, pilot_id, pilot_name, start_dt, end_dt, assignment=None, title=''):
    intervals_by_pilot.setdefault(pilot_id, {
        'name': pilot_name,
        'intervals': [],
    })['intervals'].append({
        'assignment': assignment,
        'title': title or (assignment.display_title if assignment else 'Scheduled event'),
        'start': start_dt,
        'end': end_dt,
    })


def add_meeting_crew_intervals(intervals_by_pilot, start_dt, end_dt, attendees, poc, title, people_lookup, assignment=None):
    for person in get_meeting_people_for_conflicts(attendees, poc, people_lookup):
        pilot_id = get_meeting_pilot_id(person)
        if pilot_id is None:
            continue
        add_crew_interval(
            intervals_by_pilot,
            pilot_id,
            person['name'],
            start_dt,
            end_dt,
            assignment=assignment,
            title=title,
        )


def get_meeting_override_ids_by_date(assignments):
    override_ids_by_date = {}
    for assignment in assignments:
        if assignment.lane != ScheduleAssignment.MEETING:
            continue
        override_id = get_meeting_override_id(assignment.notes)
        if override_id:
            override_ids_by_date.setdefault(assignment.schedule_date, set()).add(override_id)
    return override_ids_by_date


def validate_new_node_lane(node_type, node_id, lane):
    if node_type == 'code':
        code = get_optional_model(ScheduleCode, node_id)
        if code and code.code_type == ScheduleCode.NOTE:
            return '' if lane == code.note_lane else 'Notes can only go in their selected section.'
    if not current_unit().flies_aircraft:
        support_lanes = {key for key, _ in SUPPORT_SCHEDULE_LANES}
        return '' if node_type == 'notes' and lane in support_lanes else 'Only S-1 through S-6 notes can be placed on this schedule.'
    if node_type == 'notes':
        return ''
    if node_type == 'roster_event':
        return '' if lane == ScheduleAssignment.ROSTER else 'S-1 roster nodes can only go in the S-1 dashboard dropdown.'
    if lane == ScheduleAssignment.ROSTER:
        return 'Only S-1 roster nodes can go in the S-1 dashboard dropdown.'

    s_shop_lanes = set(S_SHOP_DASHBOARD_LANES.values())
    if lane in s_shop_lanes:
        if node_type == 'external_agency':
            agency = get_optional_model(ExternalAgency, node_id)
            if agency and get_external_agency_schedule_lane(agency) == lane:
                return ''
            return 'External agency nodes can only go in their matching dashboard dropdown.'
        if node_type != 'code':
            return 'Only matching S-shop nodes can go in this dashboard dropdown.'
        code = get_optional_model(ScheduleCode, node_id)
        if not code or code.code_type not in S_SHOP_CODE_TYPE_VALUES or get_s_shop_lane_for_code_type(code.code_type) != lane:
            return 'Only matching S-shop nodes can go in this dashboard dropdown.'
        return ''
    if is_s_shop_lane(lane):
        return 'S-shop lanes are managed from the S-shop pages.'
    if node_type == 'pilot' and lane not in (ScheduleAssignment.FLIGHTS, ScheduleAssignment.SIMULATOR):
        return 'Pilot names can only go in Flights or Simulator.'
    if node_type == 'flight_event' and lane != ScheduleAssignment.FLIGHTS:
        return 'Flight event nodes can only go in Flights.'
    if node_type == 'sim_event' and lane != ScheduleAssignment.SIMULATOR:
        return 'Simulator event nodes can only go in Simulator.'

    if node_type == 'code':
        code = get_optional_model(ScheduleCode, node_id)
        if code and code.code_type in S_SHOP_CODE_TYPE_VALUES:
            return get_s_shop_lane_error_for_code_type(code.code_type)
        if code and code.code_type in (ScheduleCode.DUTY, ScheduleCode.SNIV) and lane != ScheduleAssignment.PLANNED_FLOW:
            return 'Duty and SNIV nodes can only go in Duties and Snivs.'
        if lane == ScheduleAssignment.PLANNED_FLOW and (not code or code.code_type not in (ScheduleCode.DUTY, ScheduleCode.SNIV)):
            return 'Only duty and SNIV nodes can go in Duties and Snivs.'
        if code and code.code_type == ScheduleCode.AIRSPACE and lane != ScheduleAssignment.AIRSPACE:
            return 'Airspace nodes can only go in Airspace.'
        if lane == ScheduleAssignment.AIRSPACE and (not code or code.code_type != ScheduleCode.AIRSPACE):
            return 'Only airspace nodes can go in Airspace.'
        if code and code.code_type == ScheduleCode.MX and lane != ScheduleAssignment.MAINTENANCE:
            return 'MX nodes can only go in Maintenance.'
        if lane == ScheduleAssignment.MAINTENANCE and (not code or code.code_type != ScheduleCode.MX):
            return 'Only MX nodes can go in Maintenance.'
    if node_type in ('meeting', 'one_time_meeting') and lane != ScheduleAssignment.MEETING:
        return 'Meetings can only go in Meeting.'

    if lane == ScheduleAssignment.AIRSPACE and node_type != 'code':
        return 'Only airspace nodes can go in Airspace.'
    if lane == ScheduleAssignment.PLANNED_FLOW and node_type not in ('code', 'sniv'):
        return 'Only duty and SNIV nodes can go in Duties and Snivs.'
    if lane == ScheduleAssignment.MAINTENANCE and node_type != 'code':
        return 'Only MX nodes can go in Maintenance.'

    if node_type == 'external_agency':
        agency = get_optional_model(ExternalAgency, node_id)
        expected_lane = get_external_agency_schedule_lane(agency)
        if lane != expected_lane:
            return get_external_agency_lane_error(agency)
    if lane == ScheduleAssignment.MEETING and node_type not in ('meeting', 'one_time_meeting'):
        return 'Only meeting nodes can go in Meeting.'

    return ''


def build_crew_day_rest_check(selected_date):
    start_date = selected_date - timedelta(days=1)
    end_date = selected_date + timedelta(days=1)
    crew_assignment_filter = (
        Q(lane__in=CREW_DAY_LANES) & (Q(pilot__isnull=False) | Q(secondary_pilot__isnull=False))
    ) | Q(lane=ScheduleAssignment.MEETING)
    assignments = ScheduleAssignment.objects.select_related('pilot', 'secondary_pilot', 'code').prefetch_related('additional_codes').filter(
        schedule_date__gte=start_date,
        schedule_date__lte=end_date,
    ).filter(crew_assignment_filter)
    intervals_by_pilot = {}
    meeting_people_lookup = build_meeting_person_lookup()

    for assignment in assignments:
        if is_note_assignment(assignment) or (assignment.lane == ScheduleAssignment.FLIGHTS and not is_flight_event_assignment(assignment)):
            continue
        start_dt, end_dt = get_assignment_datetimes(assignment)
        start_dt -= timedelta(minutes=get_assignment_brief_slots(assignment) * SLOT_MINUTES)
        end_dt += timedelta(minutes=get_assignment_debrief_slots(assignment) * SLOT_MINUTES)
        for pilot in (assignment.pilot, assignment.secondary_pilot):
            if not pilot:
                continue
            add_crew_interval(
                intervals_by_pilot,
                pilot.id,
                pilot.name,
                start_dt,
                end_dt,
                assignment=assignment,
                title=assignment.display_title,
            )
        if assignment.lane == ScheduleAssignment.MEETING:
            add_meeting_crew_intervals(
                intervals_by_pilot,
                start_dt,
                end_dt,
                assignment.meeting_attendees,
                assignment.meeting_poc,
                f'Meeting: {assignment.display_title}',
                meeting_people_lookup,
                assignment=assignment,
            )

    meeting_override_ids_by_date = get_meeting_override_ids_by_date(assignments)
    recurring_meetings = DefaultMeeting.objects.filter(is_active=True)
    current_date = start_date
    while current_date <= end_date:
        override_ids = meeting_override_ids_by_date.get(current_date, set())
        for meeting in recurring_meetings:
            if not meeting.applies_to(current_date) or meeting.id in override_ids:
                continue
            start_dt, end_dt = get_meeting_datetimes(current_date, meeting.start_time, meeting.end_time)
            add_meeting_crew_intervals(
                intervals_by_pilot,
                start_dt,
                end_dt,
                meeting.attendees,
                meeting.poc,
                f'Meeting: {meeting.title}',
                meeting_people_lookup,
            )
        current_date += timedelta(days=1)

    violations = []
    for pilot_data in intervals_by_pilot.values():
        intervals = sorted(pilot_data['intervals'], key=lambda item: item['start'])
        selected_intervals = [interval for interval in intervals if (
            interval['assignment'].schedule_date if interval['assignment'] else interval['start'].date()) == selected_date]
        flights = [interval for interval in selected_intervals if interval['assignment'] and is_flight_event_assignment(interval['assignment'])]

        if flights:
            from .currency import assignment_environment
            for interval in flights:
                if not assignment_environment(interval['assignment']):
                    violations.append({'pilot': pilot_data['name'], 'type': 'Missing Data',
                        'message': f'{pilot_data["name"]}: set the flight code Environment to Day or Night, or select an airfield to check crew day.'})
            first_start = min(interval['start'] for interval in selected_intervals)
            last_end = max(get_assignment_datetimes(interval['assignment'])[1] for interval in flights)
            crew_day_minutes = int((last_end - first_start).total_seconds() / 60)
            night_limited = any(
                interval['assignment'] and is_flight_past_night_crew_threshold(interval['assignment'])
                for interval in flights
            )
            max_minutes = 10 * 60 if night_limited else 12 * 60
            if crew_day_minutes > max_minutes:
                limit_label = '10 hour night crew day' if night_limited else '12 hour crew day'
                violations.append({
                    'pilot': pilot_data['name'],
                    'type': 'Crew Day',
                    'message': (
                        f'{pilot_data["name"]} exceeds the {limit_label}: '
                        f'{format_hours(crew_day_minutes)} from first event/brief to last landing '
                        f'on {selected_date.strftime("%d %b")}.'
                    ),
                })

        duty_days = {}
        for interval in intervals:
            day = interval['assignment'].schedule_date if interval['assignment'] else interval['start'].date()
            duty_days.setdefault(day, []).append(interval)
        ordered_days = sorted(duty_days)
        for previous_day, next_day in zip(ordered_days, ordered_days[1:]):
            if selected_date not in (previous_day, next_day):
                continue
            previous_interval = max(duty_days[previous_day], key=lambda item: item['end'])
            next_interval = min(duty_days[next_day], key=lambda item: item['start'])
            rest_minutes = (next_interval['start'] - previous_interval['end']).total_seconds() / 60
            if rest_minutes < 10 * 60:
                violations.append({
                    'pilot': pilot_data['name'],
                    'type': 'Crew Rest',
                    'message': (
                        f'{pilot_data["name"]} has {format_hours(rest_minutes)} rest (10 hours required) between '
                        f'{previous_interval["title"]} ending {previous_interval["end"].strftime("%d %b %H%M")} and '
                        f'{next_interval["title"]} starting {next_interval["start"].strftime("%d %b %H%M")}.'
                    ),
                })

    return {
        'ok': not violations,
        'selected_date': selected_date.isoformat(),
        'violations': violations,
    }


def is_flight_past_night_crew_threshold(assignment):
    if assignment.lane != ScheduleAssignment.FLIGHTS:
        return False
    from .currency import assignment_environment
    environment = assignment_environment(assignment)
    if environment:
        return environment == 'night'
    start_dt, end_dt = get_assignment_datetimes(assignment)
    airport = (assignment.arrival_airport or assignment.departure_airport or '').upper()
    current_date = start_dt.date()

    while current_date <= end_dt.date():
        _sunrise_dt, sunset_dt = get_daylight_window(current_date, airport)
        night_threshold = sunset_dt + timedelta(minutes=NIGHT_CREW_DAY_BUFFER_MINUTES)
        if end_dt >= night_threshold:
            return True
        current_date += timedelta(days=1)

    return False


def get_daylight_window(date_value, airport):
    data = AIRPORT_SUN_DATA.get(airport)
    sunrise_text, sunset_text = calculate_sunrise_sunset(date_value, data['lat'], data['lon']) if data else ('0600', '1800')
    sunrise_time = parse_sun_time(sunrise_text, '0600')
    sunset_time = parse_sun_time(sunset_text, '1800')
    return datetime.combine(date_value, sunrise_time), datetime.combine(date_value, sunset_time)


def parse_sun_time(value, fallback):
    try:
        return datetime.strptime(value or fallback, '%H%M').time()
    except ValueError:
        return datetime.strptime(fallback, '%H%M').time()


def build_schedule_conflict_check(selected_date):
    assignments = list(ScheduleAssignment.objects.select_related(
        'pilot',
        'secondary_pilot',
        'code',
        'external_agency',
    ).filter(schedule_date=selected_date))
    intervals_by_person = {}
    external_intervals = {}
    meeting_people_lookup = build_meeting_person_lookup()
    roster_people_by_event = build_roster_event_people_for_conflicts(assignments)

    def add_person_interval(key, name, start_dt, end_dt, title, node_key):
        intervals = intervals_by_person.setdefault(key, {
            'name': name,
            'intervals': [],
        })['intervals']
        interval = (start_dt, end_dt, title, node_key)
        if interval not in intervals:
            intervals.append(interval)

    for assignment in assignments:
        start_dt, end_dt = get_assignment_conflict_datetimes(assignment)
        title = get_assignment_conflict_title(assignment)
        node_key = f'assignment:{assignment.pk}'
        for pilot in (assignment.pilot, assignment.secondary_pilot):
            if pilot:
                add_person_interval(f'pilot:{pilot.id}', pilot.name, start_dt, end_dt, title, node_key)
        if assignment.lane == ScheduleAssignment.MEETING:
            for person in get_meeting_people_for_conflicts(
                assignment.meeting_attendees,
                assignment.meeting_poc,
                meeting_people_lookup,
            ):
                add_person_interval(
                    person['key'],
                    person['name'],
                    start_dt,
                    end_dt,
                    title,
                    node_key,
                )
        if assignment.lane == ScheduleAssignment.ROSTER:
            roster_event_id = get_roster_event_assignment_id(assignment.notes)
            for person in roster_people_by_event.get(roster_event_id, []):
                add_person_interval(
                    person['key'],
                    person['name'],
                    start_dt,
                    end_dt,
                    title,
                    node_key,
                )
        if assignment.external_agency:
            external_intervals.setdefault(assignment.external_agency_id, {
                'name': assignment.external_agency.name,
                'intervals': [],
            })['intervals'].append((start_dt, end_dt, title, node_key))

    meeting_override_ids = get_meeting_override_ids(assignments)
    recurring_meetings = DefaultMeeting.objects.filter(is_active=True)
    for meeting in recurring_meetings:
        if not meeting.applies_to(selected_date) or meeting.id in meeting_override_ids:
            continue
        start_dt, end_dt = get_meeting_datetimes(selected_date, meeting.start_time, meeting.end_time)
        for person in get_meeting_people_for_conflicts(meeting.attendees, meeting.poc, meeting_people_lookup):
            add_person_interval(
                person['key'],
                person['name'],
                start_dt,
                end_dt,
                f'Meeting: {meeting.title}',
                f'meeting:{meeting.pk}',
            )

    violations = []
    violations.extend(find_gdo_sdo_next_day_violations(selected_date, assignments))
    for person in intervals_by_person.values():
        violations.extend(find_overlap_violations(person['name'], person['intervals'], 'Schedule Conflict'))
    for agency in external_intervals.values():
        violations.extend(find_overlap_violations(agency['name'], agency['intervals'], 'External Agency Conflict'))

    return {
        'ok': not violations,
        'selected_date': selected_date.isoformat(),
        'violations': violations,
        'conflicting_node_keys': sorted({key for violation in violations for key in violation['node_keys']}),
    }


def find_gdo_sdo_next_day_violations(selected_date, assignments):
    previous_day_duties = get_previous_day_gdo_sdo_duties_by_pilot(selected_date)
    if not previous_day_duties:
        return []

    violations = []
    for assignment in assignments:
        if not is_gdo_sdo_next_day_restricted_assignment(assignment):
            continue

        start_dt, end_dt = get_assignment_datetimes(assignment)
        title = get_assignment_conflict_title(assignment)
        for pilot in (assignment.pilot, assignment.secondary_pilot):
            if not pilot or pilot.id not in previous_day_duties:
                continue
            for duty in previous_day_duties[pilot.id]['duties']:
                duty_start, duty_end = duty['start_dt'], duty['end_dt']
                violations.append({
                    'person': pilot.name,
                    'type': 'GDO/SDO Next-Day Restriction',
                    'node_keys': [f'assignment:{assignment.pk}'],
                    'message': (
                        f'{pilot.name} stood {duty["title"]} on {duty_start.strftime("%d %b")} '
                        f'({duty_start.strftime("%H%M")}-{duty_end.strftime("%H%M")}) and is scheduled for '
                        f'{title} on {selected_date.strftime("%d %b")} '
                        f'({start_dt.strftime("%H%M")}-{end_dt.strftime("%H%M")}). '
                        'Pilots who stood GDO or SDO the day prior cannot be scheduled for flights, simulators, or duty.'
                    ),
                })
    return violations


def get_previous_day_gdo_sdo_duties_by_pilot(selected_date):
    previous_date = selected_date - timedelta(days=1)
    assignments = ScheduleAssignment.objects.select_related(
        'pilot',
        'secondary_pilot',
        'code',
    ).filter(
        schedule_date=previous_date,
        lane=ScheduleAssignment.PLANNED_FLOW,
        code__code_type=ScheduleCode.DUTY,
    )

    duties_by_pilot = {}
    for assignment in assignments:
        if not is_gdo_sdo_duty_assignment(assignment):
            continue
        start_dt, end_dt = get_assignment_datetimes(assignment)
        for pilot in (assignment.pilot, assignment.secondary_pilot):
            if not pilot:
                continue
            duties_by_pilot.setdefault(pilot.id, {
                'pilot': pilot,
                'duties': [],
            })['duties'].append({
                'title': assignment.display_title,
                'start_dt': start_dt,
                'end_dt': end_dt,
            })
    return duties_by_pilot


def get_assignment_conflict_datetimes(assignment):
    start_dt, end_dt = get_assignment_datetimes(assignment)
    if has_visual_brief_debrief(assignment):
        brief_minutes = get_assignment_brief_slots(assignment) * SLOT_MINUTES
        debrief_minutes = get_assignment_debrief_slots(assignment) * SLOT_MINUTES
        if brief_minutes:
            start_dt -= timedelta(minutes=brief_minutes)
        if debrief_minutes:
            end_dt += timedelta(minutes=debrief_minutes)
    return start_dt, end_dt


def get_assignment_conflict_title(assignment):
    prefix = ''
    if assignment.lane == ScheduleAssignment.MEETING:
        prefix = 'Meeting: '
    elif assignment.lane == ScheduleAssignment.ROSTER:
        prefix = 'Roster: '

    title = f'{prefix}{assignment.display_title}'
    if has_visual_brief_debrief(assignment):
        parts = []
        if get_assignment_brief_slots(assignment):
            parts.append('brief')
        if get_assignment_debrief_slots(assignment):
            parts.append('debrief')
        if parts:
            title = f'{title} including {"/".join(parts)}'
    return title


def build_currency_check(selected_date):
    from .currency import build_currency_assessment
    return build_currency_assessment(selected_date)


def build_legacy_currency_check(selected_date):
    rules = list(CurrencyRule.objects.select_related('event_code', 'required_code').filter(is_active=True))
    if not rules:
        return {
            'ok': True,
            'selected_date': selected_date.isoformat(),
            'violations': [],
            'message': 'No active currency rules are configured.',
        }

    assignments = ScheduleAssignment.objects.select_related('pilot', 'secondary_pilot', 'code').prefetch_related('additional_codes').filter(
        schedule_date=selected_date,
        lane__in=(ScheduleAssignment.FLIGHTS, ScheduleAssignment.SIMULATOR),
        code__isnull=False,
    )
    rules_by_event = {}
    for rule in rules:
        rules_by_event.setdefault(rule.event_code_id, []).append(rule)

    violations = []
    for assignment in assignments:
        assignment_rules = [rule for code in assignment.get_assigned_codes() for rule in rules_by_event.get(code.pk, [])]
        if not assignment_rules:
            continue
        start_dt, _end_dt = get_assignment_datetimes(assignment)
        for pilot in (assignment.pilot, assignment.secondary_pilot):
            if not pilot:
                continue
            for rule in assignment_rules:
                lookback_start = start_dt - timedelta(days=rule.lookback_days)
                prior = ScheduleAssignment.objects.select_related('code').prefetch_related('additional_codes').filter(
                    Q(pilot=pilot) | Q(secondary_pilot=pilot),
                    schedule_date__gte=lookback_start.date(),
                    schedule_date__lte=selected_date,
                ).exclude(pk=assignment.pk)
                is_current = any(
                    assignment_satisfies_currency_code(item, rule.required_code)
                    and get_assignment_datetimes(item)[1] <= start_dt
                    for item in prior
                )
                if not is_current:
                    violations.append({
                        'pilot': pilot.name,
                        'type': 'Currency',
                        'message': (
                            f'{pilot.name} is not current for {rule.event_code.code}: '
                            f'{rule.required_code.code} required within {rule.lookback_days} days.'
                        ),
                    })
    return {
        'ok': not violations,
        'selected_date': selected_date.isoformat(),
        'violations': violations,
    }


def assignment_satisfies_currency_code(assignment, required_code):
    if not required_code:
        return False
    if any(code.pk == required_code.id for code in assignment.get_assigned_codes()):
        return True
    lead_rehack_code = get_assignment_lead_rehack_code(assignment)
    return bool(lead_rehack_code and lead_rehack_code == required_code.code)


def find_overlap_violations(name, intervals, conflict_type):
    violations = []
    sorted_intervals = sorted(intervals, key=lambda item: item[0])
    for index, first in enumerate(sorted_intervals):
        first_start, first_end, first_title, first_key = first
        for second in sorted_intervals[index + 1:]:
            second_start, second_end, second_title, second_key = second
            if second_start >= first_end:
                break
            if first_key == second_key:
                continue
            violations.append({
                'person': name,
                'type': conflict_type,
                'node_keys': [first_key, second_key],
                'message': (
                    f'{name} is double scheduled: {first_title} '
                    f'({first_start.strftime("%H%M")}-{first_end.strftime("%H%M")}) overlaps '
                    f'{second_title} ({second_start.strftime("%H%M")}-{second_end.strftime("%H%M")}).'
                ),
            })
    return violations


def update_assignment_weather(assignment):
    airports = []
    if assignment.departure_airport:
        airports.append(assignment.departure_airport)
    if assignment.arrival_airport and assignment.arrival_airport not in airports:
        airports.append(assignment.arrival_airport)
    if not airports:
        assignment.start_weather = ''
        assignment.end_weather = ''
        return {'source': 'AviationWeather.gov TAF', 'error': ''}

    tafs, error = get_tafs(airports)
    start_dt, end_dt = get_assignment_datetimes(assignment)
    start_icon = get_forecast_weather_icon(tafs.get(assignment.departure_airport), start_dt)
    end_icon = get_forecast_weather_icon(tafs.get(assignment.arrival_airport), end_dt)
    assignment.start_weather = start_icon
    assignment.end_weather = end_icon
    return {'source': 'AviationWeather.gov TAF', 'error': error or ''}


def get_forecast_weather_icon(taf, target_dt):
    if not taf or not target_dt:
        return ''
    forecasts = taf.get('fcsts') or taf.get('forecast') or []
    target_dt = timezone.make_aware(target_dt, timezone.get_current_timezone()) if timezone.is_naive(target_dt) else target_dt
    target_dt = timezone.localtime(target_dt)

    fallback = None
    for forecast in forecasts:
        if fallback is None:
            fallback = forecast
        start = parse_awc_datetime(forecast.get('timeFrom') or forecast.get('validTimeFrom'))
        end = parse_awc_datetime(forecast.get('timeTo') or forecast.get('validTimeTo'))
        if start and end and timezone.localtime(start) <= target_dt <= timezone.localtime(end):
            return weather_icon_from_forecast(forecast)

    return weather_icon_from_forecast(fallback) if fallback else ''


def parse_awc_datetime(value):
    if not value:
        return None
    if isinstance(value, datetime):
        parsed = value
    else:
        parsed = parse_datetime(str(value))
    if not parsed:
        return None
    if timezone.is_naive(parsed):
        parsed = timezone.make_aware(parsed, dt_timezone.utc)
    return parsed


def weather_icon_from_forecast(forecast):
    if not forecast:
        return ''
    weather = (forecast.get('wxString') or '').upper()
    if any(token in weather for token in ('TS', '+TS', 'VCTS')):
        return ScheduleAssignment.WEATHER_THUNDERSTORMS
    if any(token in weather for token in ('RA', 'SHRA', 'DZ', 'FZRA')):
        return ScheduleAssignment.WEATHER_RAIN
    if any(token in weather for token in ('FG', 'BR', 'HZ')):
        return ScheduleAssignment.WEATHER_FOG

    cloud_text = ' '.join(str(cloud) for cloud in (forecast.get('clouds') or forecast.get('cloudsList') or []))
    combined = f'{weather} {cloud_text}'.upper()
    if 'OVC' in combined or 'BKN' in combined:
        return ScheduleAssignment.WEATHER_CLOUDY
    if 'SCT' in combined or 'FEW' in combined:
        return ScheduleAssignment.WEATHER_PARTLY_SUNNY
    return ScheduleAssignment.WEATHER_SUN


def get_assignment_datetimes(assignment):
    start_dt = datetime.combine(assignment.schedule_date, assignment.start_time)
    end_dt = datetime.combine(assignment.schedule_date, assignment.end_time)
    if end_dt <= start_dt:
        end_dt += timedelta(days=1)
    return start_dt, end_dt


def overlap_minutes(start, end, window_start, window_end):
    overlap_start = max(start, window_start)
    overlap_end = min(end, window_end)
    if overlap_end <= overlap_start:
        return 0
    return int((overlap_end - overlap_start).total_seconds() / 60)


def format_hours(minutes):
    hours = minutes / 60
    return f'{hours:.1f} hours'


class BattleRhythmView(LoginRequiredMixin, View):
    def get(self, request, *args, **kwargs):
        if not can_manage_unit(request.user):
            messages.error(request, 'Only admins can edit battle rhythm meetings.')
            return redirect('events:home')

        return render(request, 'events/battle_rhythm.html', self.get_context(request))

    def post(self, request, *args, **kwargs):
        if not can_manage_unit(request.user):
            messages.error(request, 'Only admins can edit battle rhythm meetings.')
            return redirect('events:home')

        form_type = request.POST.get('form_type')
        if form_type == 'recurring':
            meeting = get_optional_model(DefaultMeeting, request.POST.get('meeting_id'))
            form = BattleRhythmMeetingForm(request.POST, instance=meeting)
            if form.is_valid():
                form.save()
                return redirect('events:battle-rhythm')
            return render(request, 'events/battle_rhythm.html', self.get_context(request, recurring_form=form, editing_meeting=meeting))

        messages.error(request, 'Choose a meeting form to save.')
        return redirect('events:battle-rhythm')

    def get_context(self, request, recurring_form=None, editing_meeting=None):
        if not editing_meeting:
            editing_meeting = get_optional_model(DefaultMeeting, request.GET.get('meeting'))

        return {
            'recurring_form': recurring_form or BattleRhythmMeetingForm(instance=editing_meeting),
            'editing_meeting': editing_meeting,
            'recurring_meetings': DefaultMeeting.objects.filter(is_active=True),
            'meeting_people': build_meeting_person_options(),
        }


@method_decorator(require_POST, name='dispatch')
class BattleRhythmMeetingRemoveView(LoginRequiredMixin, View):
    def post(self, request, pk, *args, **kwargs):
        if not can_manage_unit(request.user):
            messages.error(request, 'Only admins can edit battle rhythm meetings.')
            return redirect('events:home')

        meeting = get_object_or_404(DefaultMeeting, pk=pk)
        meeting.is_active = False
        meeting.save(update_fields=['is_active'])
        return redirect('events:battle-rhythm')


class SCLConfigurationView(LoginRequiredMixin, View):
    def get(self, request):
        instance = get_object_or_404(SCLConfiguration, pk=request.GET['scl'], is_active=True) if request.GET.get('scl') else None
        return self.render_page(request, instance=instance)

    def post(self, request):
        if not can_manage_unit(request.user):
            return JsonResponse({'error': 'Approved unit admin access is required.'}, status=403)
        instance = get_object_or_404(SCLConfiguration, pk=request.POST['scl_id'], is_active=True) if request.POST.get('scl_id') else None
        form = SCLConfigurationForm(request.POST, instance=instance)
        if form.is_valid():
            try:
                with transaction.atomic():
                    form.save()
            except IntegrityError:
                if not SCLConfiguration.objects.filter(code=form.cleaned_data['code'], is_active=True).exists():
                    raise
                form.add_error('code', 'This SCL already exists.')
            else:
                return redirect('events:scl-configurations')
        return self.render_page(request, form=form, instance=instance)

    def render_page(self, request, form=None, instance=None):
        return render(request, 'events/scl_configurations.html', {
            'form': form if form is not None else SCLConfigurationForm(instance=instance),
            'editing_scl': instance, 'scl_configurations': SCLConfiguration.objects.filter(is_active=True),
        })


@method_decorator(require_POST, name='dispatch')
class SCLConfigurationRemoveView(LoginRequiredMixin, View):
    def post(self, request, pk):
        if not can_manage_unit(request.user):
            return JsonResponse({'error': 'Approved unit admin access is required.'}, status=403)
        configuration = get_object_or_404(SCLConfiguration, pk=pk, is_active=True)
        configuration.is_active = False
        configuration.save(update_fields=['is_active', 'updated_at'])
        return redirect('events:scl-configurations')


class WebsiteLinksView(LoginRequiredMixin, View):
    def get(self, request, *args, **kwargs):
        editing_link = None
        if can_manage_unit(request.user) and request.GET.get('link'):
            editing_link = get_optional_model(WebsiteLink, request.GET['link'])
            if not editing_link or not editing_link.is_active:
                raise Http404('Link not found.')
        return render(request, 'events/website_links.html', self.get_context(editing_link=editing_link))

    def post(self, request, *args, **kwargs):
        if not can_manage_unit(request.user):
            return JsonResponse({'error': 'Approved admin access is required for this unit.'}, status=403)
        editing_link = None
        if request.POST.get('link_id'):
            editing_link = get_optional_model(WebsiteLink, request.POST['link_id'])
            if not editing_link or not editing_link.is_active:
                raise Http404('Link not found.')
        form = WebsiteLinkForm(request.POST, instance=editing_link)
        if form.is_valid():
            form.save()
            return redirect('events:links')
        return render(request, 'events/website_links.html', self.get_context(form=form, editing_link=editing_link))

    @staticmethod
    def get_context(form=None, editing_link=None):
        links = list(WebsiteLink.objects.filter(is_active=True))
        categories = []
        for value, label in WebsiteLink.CATEGORY_CHOICES:
            category_links = [link for link in links if link.category == value]
            if category_links:
                categories.append({'label': label, 'key': value, 'links': category_links})
        return {
            'website_links': links,
            'website_link_categories': categories,
            'form': form if form is not None else WebsiteLinkForm(instance=editing_link),
            'editing_link': editing_link,
        }


@method_decorator(require_POST, name='dispatch')
class WebsiteLinkRemoveView(LoginRequiredMixin, View):
    def post(self, request, pk, *args, **kwargs):
        if not can_manage_unit(request.user):
            return JsonResponse({'error': 'Approved admin access is required for this unit.'}, status=403)
        link = get_object_or_404(WebsiteLink, pk=pk, is_active=True)
        link.is_active = False
        link.save(update_fields=['is_active', 'updated_at'])
        return redirect('events:links')


class CurrencyRuleManageView(LoginRequiredMixin, View):
    def get(self, request, *args, **kwargs):
        if not can_manage_unit(request.user):
            messages.error(request, 'Only admins can edit currency rules.')
            return redirect('events:home')
        return render(request, 'events/currency_rules.html', self.get_context(request))

    def post(self, request, *args, **kwargs):
        if not can_manage_unit(request.user):
            messages.error(request, 'Only admins can edit currency rules.')
            return redirect('events:home')

        rule = get_optional_model(CurrencyRule, request.POST.get('rule_id'))
        form = CurrencyRuleForm(request.POST, instance=rule)
        if form.is_valid():
            form.save()
            return redirect('events:currency-rules')
        return render(request, 'events/currency_rules.html', self.get_context(request, form=form, editing_rule=rule))

    def get_context(self, request, form=None, editing_rule=None):
        if not editing_rule:
            editing_rule = get_optional_model(CurrencyRule, request.GET.get('rule'))
        from .models import CurrencyPolicy
        return {
            'currency_policies': CurrencyPolicy.objects.prefetch_related('requirements__code', 'target_codes'),
            'form': form or CurrencyRuleForm(instance=editing_rule),
            'editing_rule': editing_rule,
            'rules': CurrencyRule.objects.select_related('event_code', 'required_code').filter(is_active=True),
        }


@method_decorator(require_POST, name='dispatch')
class CurrencyRuleRemoveView(LoginRequiredMixin, View):
    def post(self, request, pk, *args, **kwargs):
        if not can_manage_unit(request.user):
            messages.error(request, 'Only admins can edit currency rules.')
            return redirect('events:home')

        rule = get_object_or_404(CurrencyRule, pk=pk)
        rule.is_active = False
        rule.save(update_fields=['is_active'])
        return redirect('events:currency-rules')


def ensure_roster_event_times(roster_event):
    if roster_event.start_time and roster_event.end_time:
        return
    today = timezone.localdate()
    if not roster_event.start_time:
        roster_event.start_time = timezone.make_aware(datetime.combine(today, time(8, 0)))
    if not roster_event.end_time:
        roster_event.end_time = timezone.make_aware(datetime.combine(today, time(17, 0)))


class RosterDashboardView(LoginRequiredMixin, View):
    shop_name = 'S-1'

    def get_shop_name(self, kwargs=None):
        return 'S-1'

    def get(self, request, *args, **kwargs):
        return render(request, 'events/rosters.html', self.get_context(request, shop_name=self.get_shop_name(kwargs)))

    def post(self, request, *args, **kwargs):
        shop_name = self.get_shop_name(kwargs)
        shop_url = get_s_shop_url(shop_name)
        if not can_edit_rosters(request.user):
            messages.error(request, 'Only admins can edit rosters.')
            return redirect(shop_url)

        form_type = request.POST.get('form_type') or 'roster_event'
        if form_type == 'personnel':
            form = PersonnelForm(request.POST)
            if form.is_valid():
                form.save()
                return redirect(shop_url)
            return render(request, 'events/rosters.html', self.get_context(request, shop_name=shop_name, personnel_form=form))

        if form_type == 'personnel_category':
            form = PersonnelCategoryForm(request.POST)
            if form.is_valid():
                form.save()
                return redirect(shop_url)
            return render(request, 'events/rosters.html', self.get_context(request, shop_name=shop_name, category_form=form))

        if form_type == 'personnel_subcategory':
            form = PersonnelSubCategoryForm(request.POST)
            if form.is_valid():
                form.save()
                return redirect(shop_url)
            return render(request, 'events/rosters.html', self.get_context(request, shop_name=shop_name, subcategory_form=form))

        if form_type == 'personnel_qualification':
            form = PersonnelQualificationForm(request.POST)
            if form.is_valid():
                form.save()
                return redirect(shop_url)
            return render(request, 'events/rosters.html', self.get_context(request, shop_name=shop_name, qualification_form=form))

        if form_type == 'personnel_category_update':
            person = get_object_or_404(Personnel, pk=request.POST.get('personnel_id'), is_active=True)
            apply_personnel_roster_profile(
                person,
                request.POST.get('category_id'),
                request.POST.get('subcategory_id'),
                request.POST.get('qualification_id'),
            )
            if request.headers.get('x-requested-with') == 'XMLHttpRequest':
                person.refresh_from_db()
                return JsonResponse({'ok': True, 'personnel': serialize_personnel_roster_profile(person)})
            return redirect(shop_url)

        if form_type not in (
            'personnel',
            'personnel_category',
            'personnel_subcategory',
            'personnel_qualification',
            'personnel_category_update',
            'roster_event',
        ):
            messages.error(request, 'That roster form is no longer used.')
            return redirect(shop_url)

        roster_event = get_optional_model(RosterEvent, request.POST.get('roster_event_id'))
        form = RosterEventForm(request.POST, instance=roster_event)
        if form.is_valid():
            with transaction.atomic():
                saved_event = form.save(commit=False)
                ensure_roster_event_times(saved_event)
                if not saved_event.created_by_id:
                    saved_event.created_by = request.user
                saved_event.save()
                form.save_recurrence(saved_event)
            return redirect(shop_url)

        return render(request, 'events/rosters.html', self.get_context(request, shop_name=shop_name, form=form, editing_event=roster_event))

    def get_context(
        self,
        request,
        shop_name=None,
        form=None,
        editing_event=None,
        personnel_form=None,
        category_form=None,
        subcategory_form=None,
        qualification_form=None,
    ):
        sync_personnel_from_pilots()
        shop_name = normalize_s_shop_name(shop_name or request.GET.get('shop') or 'S-1')
        if not editing_event:
            editing_event = get_optional_model(RosterEvent, request.GET.get('event'))
        if not form:
            if editing_event:
                form = RosterEventForm(instance=editing_event)
            else:
                today = timezone.localdate()
                form = RosterEventForm(initial={
                    'start_time': timezone.make_aware(datetime.combine(today, time(8, 0))),
                    'end_time': timezone.make_aware(datetime.combine(today, time(17, 0))),
                    'is_active': True,
                    'color': '#f0c04c',
                })
        roster_event_query = RosterEvent.objects.filter(is_active=True)
        roster_events = list(
            roster_event_query
            .select_related('exercise')
            .prefetch_related(get_roster_member_prefetch())
        )
        personnel_categories = list(PersonnelCategory.objects.filter(is_active=True).order_by('order', 'name'))
        personnel_subcategories = list(
            PersonnelSubCategory.objects
            .select_related('category')
            .filter(is_active=True, category__is_active=True)
            .order_by('category__order', 'category__name', 'order', 'name')
        )
        personnel_qualifications = list(
            PersonnelQualification.objects
            .select_related('category')
            .filter(is_active=True, category__is_active=True)
            .order_by('category__order', 'category__name', 'order', 'name')
        )
        personnel_query = Personnel.objects.filter(is_active=True)
        personnel = list(
            personnel_query
            .select_related('pilot', 'category', 'subcategory', 'qualification')
            .order_by('category__order', 'category__name', 'subcategory__order', 'subcategory__name', 'order', 'name')
        )
        personnel_items = build_roster_personnel_items(personnel, roster_events)
        roster_counts_by_personnel = {
            item['personnel'].id: item['event_count']
            for item in personnel_items
        }
        attach_roster_member_category_groups(roster_events, personnel_categories, roster_counts_by_personnel)
        return {
            'form': form,
            'editing_event': editing_event,
            'selected_shop_name': shop_name,
            'roster_dashboard_url': get_s_shop_url(shop_name),
            'roster_archive_url': get_s_shop_archive_url(shop_name),
            'personnel': personnel,
            'personnel_items': personnel_items,
            'personnel_groups': build_personnel_category_groups(personnel_items, personnel_categories),
            'personnel_categories': personnel_categories,
            'personnel_subcategories': personnel_subcategories,
            'personnel_qualifications': personnel_qualifications,
            'personnel_form': personnel_form or PersonnelForm(initial={'is_active': True, 'color': '#f0c04c'}),
            'category_form': category_form or PersonnelCategoryForm(initial={'is_active': True, 'color': '#f0c04c'}),
            'subcategory_form': subcategory_form or PersonnelSubCategoryForm(initial={'is_active': True, 'color': '#f0c04c'}),
            'qualification_form': qualification_form or PersonnelQualificationForm(),
            'roster_events': roster_events,
            'can_edit_rosters': can_edit_rosters(request.user),
        }


@method_decorator(require_POST, name='dispatch')
class RosterEventDeleteView(LoginRequiredMixin, View):
    def post(self, request, pk, *args, **kwargs):
        shop_name = normalize_s_shop_name(request.POST.get('shop') or 'S-1')
        if not can_edit_rosters(request.user):
            messages.error(request, 'Only admins can delete roster events.')
            return redirect(get_s_shop_url(shop_name))

        roster_event = get_object_or_404(RosterEvent, pk=pk)
        roster_event.is_active = False
        roster_event.save(update_fields=['is_active', 'updated_at'])
        return redirect(get_s_shop_url(shop_name))


@method_decorator(require_POST, name='dispatch')
class RosterEventRestoreView(LoginRequiredMixin, View):
    def post(self, request, pk, *args, **kwargs):
        if not can_edit_rosters(request.user):
            messages.error(request, 'Only admins can restore roster events.')
            return redirect('events:roster-archive')

        roster_event = get_object_or_404(RosterEvent, pk=pk, is_active=False)
        roster_event.is_active = True
        roster_event.save(update_fields=['is_active', 'updated_at'])
        return redirect('events:rosters')


@method_decorator(require_POST, name='dispatch')
class ArchivedRosterEventDeleteView(LoginRequiredMixin, View):
    def post(self, request, pk, *args, **kwargs):
        if not can_edit_rosters(request.user):
            messages.error(request, 'Only admins can delete archived roster events.')
            return redirect('events:roster-archive')

        roster_event = get_object_or_404(RosterEvent, pk=pk, is_active=False)
        roster_event.delete()
        return redirect('events:roster-archive')


class RosterArchiveView(LoginRequiredMixin, View):
    def get(self, request, *args, **kwargs):
        roster_events = list(
            RosterEvent.objects.filter(is_active=False)
            .select_related('exercise')
            .prefetch_related(get_roster_member_prefetch())
            .order_by('-start_time', 'title')
        )
        personnel_categories = list(PersonnelCategory.objects.filter(is_active=True).order_by('order', 'name'))
        archived_counts_by_personnel = get_roster_member_counts(roster_events)
        attach_roster_member_category_groups(roster_events, personnel_categories, archived_counts_by_personnel)
        return render(request, 'events/roster_archive.html', {
            'selected_shop_name': 'S-1',
            'roster_dashboard_url': get_s_shop_url('S-1'),
            'roster_events': roster_events,
            'can_edit_rosters': can_edit_rosters(request.user),
        })


@method_decorator(require_POST, name='dispatch')
class PersonnelDeleteView(LoginRequiredMixin, View):
    def post(self, request, pk, *args, **kwargs):
        if not can_edit_rosters(request.user):
            messages.error(request, 'Only admins can delete personnel.')
            return redirect('events:rosters')

        person = get_object_or_404(Personnel, pk=pk)
        person.is_active = False
        person.save(update_fields=['is_active', 'updated_at'])
        return redirect('events:rosters')


@method_decorator(require_POST, name='dispatch')
class PersonnelCategoryDeleteView(LoginRequiredMixin, View):
    def post(self, request, pk, *args, **kwargs):
        if not can_edit_rosters(request.user):
            messages.error(request, 'Only admins can delete personnel categories.')
            return redirect('events:rosters')

        category = get_object_or_404(PersonnelCategory, pk=pk)
        Personnel.objects.filter(category=category).update(category=None, subcategory=None, qualification=None)
        PersonnelSubCategory.objects.filter(category=category).update(is_active=False)
        PersonnelQualification.objects.filter(category=category).update(is_active=False)
        category.is_active = False
        category.save(update_fields=['is_active'])
        return redirect('events:rosters')


@method_decorator(require_POST, name='dispatch')
class PersonnelSubCategoryDeleteView(LoginRequiredMixin, View):
    def post(self, request, pk, *args, **kwargs):
        if not can_edit_rosters(request.user):
            messages.error(request, 'Only admins can delete personnel subcategories.')
            return redirect('events:rosters')

        subcategory = get_object_or_404(PersonnelSubCategory, pk=pk)
        Personnel.objects.filter(subcategory=subcategory).update(subcategory=None, qualification=None)
        PersonnelQualification.objects.filter(subcategory=subcategory).update(is_active=False)
        subcategory.is_active = False
        subcategory.save(update_fields=['is_active'])
        return redirect('events:rosters')


@method_decorator(require_POST, name='dispatch')
class PersonnelQualificationDeleteView(LoginRequiredMixin, View):
    def post(self, request, pk, *args, **kwargs):
        if not can_edit_rosters(request.user):
            messages.error(request, 'Only admins can delete personnel qualifications.')
            return redirect('events:rosters')

        qualification = get_object_or_404(PersonnelQualification, pk=pk)
        Personnel.objects.filter(qualification=qualification).update(qualification=None)
        qualification.is_active = False
        qualification.save(update_fields=['is_active'])
        return redirect('events:rosters')


@method_decorator(require_POST, name='dispatch')
class RosterMovePilotView(LoginRequiredMixin, View):
    def post(self, request, *args, **kwargs):
        if not can_edit_rosters(request.user):
            return JsonResponse({'error': 'Only admins can move roster personnel.'}, status=403)

        person = get_roster_person_from_request(request)
        source_event_id = request.POST.get('source_event_id') or ''
        target_event_id = request.POST.get('target_event_id') or ''
        confirm_multi_roster = request.POST.get('confirm_multi_roster') == 'true'
        source_event = get_optional_model(RosterEvent, source_event_id)

        if not target_event_id:
            if source_event:
                delete_roster_membership(source_event, person)
            roster_count = get_active_roster_count_for_personnel(person)
            return JsonResponse({
                'ok': True,
                'personnel_id': person.id,
                'personnel_name': person.name,
                'pilot_id': person.pilot_id or '',
                'pilot_name': person.pilot.name if person.pilot else '',
                'personnel_color': person.color,
                'category_id': person.category_id or '',
                'category_name': person.category.name if person.category else '',
                'category_color': person.category.color if person.category else '#f0c04c',
                'qualification_id': person.qualification_id or '',
                'qualification_name': person.qualification.name if person.qualification else '',
                'roster_count': roster_count,
                'source_event_id': source_event_id,
                'target_event_id': '',
            })

        target_event = get_object_or_404(RosterEvent, pk=target_event_id, is_active=True)
        membership_query = Q(personnel=person)
        if person.pilot_id:
            membership_query |= Q(pilot=person.pilot)
        existing_memberships = list(RosterEventMember.objects.select_related('roster_event').filter(
            membership_query,
            roster_event__is_active=True,
        ).exclude(roster_event=target_event))
        if existing_memberships and not confirm_multi_roster:
            roster_names = ', '.join(member.roster_event.title for member in existing_memberships)
            return JsonResponse({
                'requires_confirmation': True,
                'message': (
                    f'{person.name} is already on {roster_names}. '
                    f'Add {person.name} to {target_event.title} too?'
                ),
                'personnel_id': person.id,
                'personnel_name': person.name,
                'pilot_id': person.pilot_id or '',
                'pilot_name': person.pilot.name if person.pilot else '',
                'personnel_color': person.color,
                'category_id': person.category_id or '',
                'category_name': person.category.name if person.category else '',
                'category_color': person.category.color if person.category else '#f0c04c',
                'qualification_id': person.qualification_id or '',
                'qualification_name': person.qualification.name if person.qualification else '',
                'source_event_id': source_event_id,
                'target_event_id': str(target_event.id),
            }, status=409)

        if source_event and source_event.id != target_event.id and not confirm_multi_roster:
            delete_roster_membership(source_event, person)
        existing_query = Q(personnel=person)
        if person.pilot_id:
            existing_query |= Q(pilot=person.pilot)
        member = RosterEventMember.objects.filter(roster_event=target_event).filter(existing_query).first()
        if member:
            member.personnel = person
            if person.pilot_id:
                member.pilot = person.pilot
            member.save(update_fields=['personnel', 'pilot'])
        else:
            RosterEventMember.objects.create(
                roster_event=target_event,
                personnel=person,
                pilot=person.pilot,
            )
        roster_count = get_active_roster_count_for_personnel(person)
        return JsonResponse({
            'ok': True,
            'personnel_id': person.id,
            'personnel_name': person.name,
            'pilot_id': person.pilot_id or '',
            'pilot_name': person.pilot.name if person.pilot else '',
            'personnel_color': person.color,
            'category_id': person.category_id or '',
            'category_name': person.category.name if person.category else '',
            'category_color': person.category.color if person.category else '#f0c04c',
            'qualification_id': person.qualification_id or '',
            'qualification_name': person.qualification.name if person.qualification else '',
            'roster_count': roster_count,
            'confirmed_multi_roster': confirm_multi_roster,
            'source_event_id': source_event_id,
            'target_event_id': str(target_event.id),
        })


def get_roster_person_from_request(request):
    personnel_id = request.POST.get('personnel_id')
    if personnel_id:
        return get_object_or_404(Personnel, pk=personnel_id, is_active=True)

    pilot = get_object_or_404(Pilot, pk=request.POST.get('pilot_id'), is_active=True)
    return get_or_create_personnel_for_pilot(pilot)


def delete_roster_membership(roster_event, person):
    query = Q(personnel=person)
    if person.pilot_id:
        query |= Q(pilot=person.pilot)
    RosterEventMember.objects.filter(roster_event=roster_event).filter(query).delete()


def get_active_roster_count_for_personnel(person):
    query = Q(personnel=person)
    if person.pilot_id:
        query |= Q(pilot=person.pilot)
    return RosterEventMember.objects.filter(
        query,
        roster_event__is_active=True,
    ).count()


def apply_personnel_roster_profile(person, category_id, subcategory_id, qualification_id):
    category = get_optional_model(PersonnelCategory, category_id)
    subcategory = get_optional_model(PersonnelSubCategory, subcategory_id)
    qualification = get_optional_model(PersonnelQualification, qualification_id)

    category = category if category and category.is_active else None
    subcategory = subcategory if subcategory and subcategory.is_active else None
    qualification = qualification if qualification and qualification.is_active else None

    if subcategory and (not category or subcategory.category_id != category.id):
        category = subcategory.category if subcategory.category.is_active else None
    if qualification:
        if not category or qualification.category_id != category.id:
            category = qualification.category if qualification.category.is_active else category

    if subcategory and category and subcategory.category_id != category.id:
        subcategory = None
    if qualification and category and qualification.category_id != category.id:
        qualification = None

    person.category = category
    person.subcategory = subcategory
    person.qualification = qualification
    person.save(update_fields=['category', 'subcategory', 'qualification', 'updated_at'])


def serialize_personnel_roster_profile(person):
    detail_label = ''
    if person.qualification:
        detail_label = person.qualification.name
    elif person.subcategory:
        detail_label = person.subcategory.name
    elif person.category:
        detail_label = person.category.name
    return {
        'personnel_id': person.id,
        'personnel_color': person.color,
        'category_id': person.category_id or '',
        'category_name': person.category.name if person.category else '',
        'category_color': person.category.color if person.category else '#f0c04c',
        'subcategory_id': person.subcategory_id or '',
        'subcategory_name': person.subcategory.name if person.subcategory else '',
        'qualification_id': person.qualification_id or '',
        'qualification_name': person.qualification.name if person.qualification else '',
        'detail_label': detail_label,
    }


def build_roster_personnel_items(personnel, roster_events):
    memberships_by_personnel = {}
    for roster_event in roster_events:
        for member in roster_event.members.all():
            if member.personnel_id:
                memberships_by_personnel.setdefault(member.personnel_id, []).append(roster_event)

    return [
        {
            'personnel': person,
            'events': memberships_by_personnel.get(person.id, []),
            'event_count': len(memberships_by_personnel.get(person.id, [])),
        }
        for person in personnel
    ]


def get_roster_member_prefetch():
    return Prefetch(
        'members',
        queryset=RosterEventMember.objects.select_related(
            'personnel__category',
            'personnel__qualification',
            'pilot',
        ).order_by(
            'personnel__category__order',
            'personnel__category__name',
            'personnel__order',
            'pilot__order',
            'personnel__name',
            'pilot__name',
        ),
    )


def get_roster_member_counts(roster_events):
    counts = {}
    for roster_event in roster_events:
        for member in roster_event.members.all():
            if member.personnel_id:
                counts[member.personnel_id] = counts.get(member.personnel_id, 0) + 1
    return counts


def attach_roster_member_category_groups(roster_events, categories, roster_counts_by_personnel):
    for roster_event in roster_events:
        roster_event.member_category_groups = build_roster_member_category_groups(
            roster_event.members.all(),
            categories,
            roster_counts_by_personnel,
        )


def build_roster_member_category_groups(members, categories, roster_counts_by_personnel):
    category_groups = [
        {
            'category': category,
            'key': str(category.id),
            'name': category.name,
            'color': category.color,
            'members': [],
        }
        for category in categories
    ]
    category_groups_by_id = {group['category'].id: group for group in category_groups}
    pilot_group = {
        'category': None,
        'key': PILOT_ROSTER_CATEGORY_KEY,
        'name': PILOT_ROSTER_CATEGORY_NAME,
        'color': PILOT_ROSTER_CATEGORY_COLOR,
        'members': [],
    }
    uncategorized = {
        'category': None,
        'key': 'uncategorized',
        'name': 'Uncategorized',
        'color': '#f0c04c',
        'members': [],
    }

    for member in members:
        person = member.personnel
        if getattr(person, 'pilot_id', None) or member.pilot_id:
            member.roster_count = roster_counts_by_personnel.get(member.personnel_id, 1 if member.personnel_id else 0)
            pilot_group['members'].append(member)
            continue
        category = getattr(person, 'category', None) if person else None
        group = category_groups_by_id.get(category.id) if category and category.is_active else uncategorized
        member.roster_count = roster_counts_by_personnel.get(member.personnel_id, 1 if member.personnel_id else 0)
        group['members'].append(member)

    groups = ([pilot_group] if pilot_group['members'] else [])
    groups += [group for group in category_groups if group['members']]
    groups += [uncategorized] if uncategorized['members'] else []
    return groups


def build_personnel_category_groups(personnel_items, categories):
    category_groups = [
        {
            'category': category,
            'key': str(category.id),
            'name': category.name,
            'color': category.color,
            'direct_items': [],
            'subgroups': [],
            'items': [],
        }
        for category in categories
    ]
    category_groups_by_id = {group['category'].id: group for group in category_groups}
    pilot_group = {
        'category': None,
        'key': PILOT_ROSTER_CATEGORY_KEY,
        'name': PILOT_ROSTER_CATEGORY_NAME,
        'color': PILOT_ROSTER_CATEGORY_COLOR,
        'direct_items': [],
        'subgroups': [],
        'items': [],
    }
    uncategorized = {
        'category': None,
        'key': 'uncategorized',
        'name': 'Uncategorized',
        'color': '#f0c04c',
        'direct_items': [],
        'subgroups': [],
        'items': [],
    }
    subgroups_by_key = {}

    for item in personnel_items:
        person = item['personnel']
        if person.pilot_id:
            pilot_group['items'].append(item)
            pilot_group['direct_items'].append(item)
            continue
        category = getattr(person, 'category', None)
        subcategory = getattr(person, 'subcategory', None)
        group = category_groups_by_id.get(category.id) if category and category.is_active else uncategorized
        group['items'].append(item)
        if subcategory and subcategory.is_active and category and subcategory.category_id == category.id:
            subgroup_key = (group['category'].id if group['category'] else 0, subcategory.id)
            if subgroup_key not in subgroups_by_key:
                subgroups_by_key[subgroup_key] = {
                    'subcategory': subcategory,
                    'name': subcategory.name,
                    'color': subcategory.color,
                    'items': [],
                }
                group['subgroups'].append(subgroups_by_key[subgroup_key])
            subgroups_by_key[subgroup_key]['items'].append(item)
        else:
            group['direct_items'].append(item)

    groups = ([pilot_group] if pilot_group['items'] else [])
    groups += [group for group in category_groups if group['items']]
    groups += [uncategorized] if uncategorized['items'] else []
    return groups


def can_edit_rosters(user):
    return can_manage_unit(user)


def sync_personnel_from_pilots():
    for pilot in Pilot.objects.filter(is_active=True).order_by('order', 'name'):
        person = Personnel.objects.filter(pilot=pilot).first()
        if not person:
            person = Personnel.objects.create(
                name=pilot.name,
                pilot=pilot,
                color=pilot.color,
                order=pilot.order,
            )
        if person:
            RosterEventMember.objects.filter(personnel__isnull=True, pilot=pilot).update(personnel=person)


def get_or_create_personnel_for_pilot(pilot):
    person = Personnel.objects.filter(pilot=pilot).first()
    if person:
        return person

    return Personnel.objects.create(
        name=pilot.name,
        pilot=pilot,
        color=pilot.color,
        order=pilot.order,
    )


class RosterManageView(LoginRequiredMixin, View):
    def get(self, request, *args, **kwargs):
        if not can_manage_unit(request.user):
            messages.error(request, 'Only admins can edit the pilot and code roster.')
            return redirect('events:home')

        return render(request, 'events/roster.html', self.get_context(request))

    def post(self, request, *args, **kwargs):
        if not can_manage_unit(request.user):
            messages.error(request, 'Only admins can edit the pilot and code roster.')
            return redirect('events:home')

        form_type = request.POST.get('form_type')
        if form_type in ('flight_clearance', 'flight_clearance_remove'):
            clearance = None
            if request.POST.get('clearance_id'):
                clearance = get_optional_model(FlightClearance, request.POST['clearance_id'])
                if clearance is None or not clearance.is_active:
                    raise Http404('Clearance not found.')
            if form_type == 'flight_clearance_remove':
                if clearance is None:
                    return HttpResponse('Select a clearance.', status=400)
                clearance.is_active = False
                clearance.save(update_fields=['is_active'])
                return redirect(f'{reverse("events:roster")}?section=airspace#flight-clearances')
            form = FlightClearanceForm(request.POST, instance=clearance, prefix='clearance')
            if form.is_valid():
                try:
                    with transaction.atomic():
                        form.save()
                except IntegrityError:
                    form.add_error('title', 'This clearance title already exists.')
                else:
                    return redirect(f'{reverse("events:roster")}?section=airspace#flight-clearances')
            return render(request, 'events/roster.html', self.get_context(request, clearance_form=form, editing_clearance=clearance))
        if form_type in ('scl_configuration', 'scl_configuration_remove'):
            configuration = None
            if request.POST.get('scl_id'):
                configuration = get_optional_model(SCLConfiguration, request.POST['scl_id'])
                if configuration is None or not configuration.is_active:
                    raise Http404('SCL not found.')
            if form_type == 'scl_configuration_remove':
                if configuration is None:
                    return HttpResponse('Select SCL.', status=400)
                configuration.is_active = False
                configuration.save(update_fields=['is_active', 'updated_at'])
                return redirect(f'{reverse("events:roster")}?section=codes#flight-code-scl')
            form = SCLConfigurationForm(request.POST, instance=configuration, prefix='scl')
            if form.is_valid():
                try:
                    with transaction.atomic():
                        form.save()
                except IntegrityError:
                    if not SCLConfiguration.objects.filter(code=form.cleaned_data['code'], is_active=True).exists():
                        raise
                    form.add_error('code', 'This SCL already exists.')
                else:
                    return redirect(f'{reverse("events:roster")}?section=codes#flight-code-scl')
            return render(request, 'events/roster.html', self.get_context(request, scl_form=form, editing_scl=configuration))
        if form_type in ('simulator_spins', 'simulator_spins_remove'):
            spins = None
            if request.POST.get('spins_id'):
                spins = get_object_or_404(SimulatorSpins, pk=request.POST['spins_id'], is_active=True)
            if form_type == 'simulator_spins_remove':
                if spins is None:
                    return HttpResponse('Select SPINS.', status=400)
                spins.is_active = False
                spins.save(update_fields=['is_active'])
                return redirect(f'{reverse("events:roster")}?section=simulators#simulator-spins')
            form = SimulatorSpinsForm(request.POST, instance=spins)
            if form.is_valid():
                try:
                    with transaction.atomic():
                        form.save()
                except IntegrityError:
                    form.add_error('title', 'This SPINS title already exists.')
                else:
                    return redirect(f'{reverse("events:roster")}?section=simulators#simulator-spins')
            return render(request, 'events/roster.html', self.get_context(request, spins_form=form, editing_spins=spins))
        if form_type == 'pilot_qualification':
            qualification = None
            if request.POST.get('qualification_id'):
                qualification = get_object_or_404(PilotQualification, pk=request.POST['qualification_id'])
            form = PilotQualificationForm(request.POST, instance=qualification)
            if form.is_valid():
                try:
                    with transaction.atomic():
                        saved_qualification = form.save()
                        if saved_qualification.color:
                            Pilot.objects.filter(qualification=saved_qualification).update(color=saved_qualification.color)
                            Personnel.objects.filter(pilot__qualification=saved_qualification).update(color=saved_qualification.color)
                except IntegrityError:
                    form.add_error('name', 'A qualification with this name already exists.')
                else:
                    return redirect(f'{reverse("events:roster")}?section=pilots#pilot-qualifications')
            return render(request, 'events/roster.html', self.get_context(
                request, qualification_form=form, editing_qualification=qualification,
            ))

        if form_type == 'pilot_qualification_status':
            qualification = get_object_or_404(PilotQualification, pk=request.POST.get('qualification_id'))
            action = request.POST.get('action')
            if action not in ('remove', 'restore'):
                return HttpResponse('Unknown qualification action.', status=400)
            qualification.is_active = action == 'restore'
            qualification.save(update_fields=['is_active'])
            return redirect(f'{reverse("events:roster")}?section=pilots#pilot-qualifications')

        if form_type == 'pilot':
            pilot = self.get_optional_object(Pilot, request.POST.get('pilot_id'))
            form = PilotRosterForm(request.POST, instance=pilot)
            if form.is_valid():
                with transaction.atomic():
                    saved_pilot = form.save()
                    Personnel.objects.filter(pilot=saved_pilot).update(color=saved_pilot.color)
                return redirect(f'{reverse("events:roster")}?section=pilots')
            return render(request, 'events/roster.html', self.get_context(request, pilot_form=form, editing_pilot=pilot))

        if form_type == 'code':
            code = self.get_optional_object(ScheduleCode, request.POST.get('code_id'))
            section = get_roster_section(request)
            form = ScheduleCodeRosterForm(request.POST, instance=code, **get_code_form_kwargs(section))
            if form.is_valid():
                form.save()
                return redirect(f'{reverse("events:roster")}?section={section}')
            return render(request, 'events/roster.html', self.get_context(request, code_form=form, editing_code=code))

        if form_type == 'airspace':
            airspace = self.get_optional_object(ScheduleCode, request.POST.get('airspace_id'))
            form = AirspaceRosterForm(request.POST, instance=airspace)
            if form.is_valid():
                saved_airspace = form.save()
                return redirect(f'{reverse("events:roster")}?section=airspace&airspace={saved_airspace.id}')
            return render(request, 'events/roster.html', self.get_context(request, airspace_form=form, editing_airspace=airspace))

        if form_type == 'airspace_subselection':
            subselection = self.get_optional_object(AirspaceSubSelection, request.POST.get('subselection_id'))
            form = AirspaceSubSelectionForm(request.POST, instance=subselection)
            if form.is_valid():
                saved_subselection = form.save()
                if request.POST.get('section') == 'airspace':
                    return redirect(f'{reverse("events:roster")}?section=airspace&airspace={saved_subselection.airspace_id}')
                return redirect(f'{reverse("events:roster")}?section=airspace_options')
            return render(request, 'events/roster.html', self.get_context(request, airspace_subselection_form=form, editing_subselection=subselection))

        if form_type == 'flight_airport':
            if not FlightAirportLocation:
                messages.error(request, 'Airport locations are not available until the FlightAirportLocation model is deployed.')
                return redirect('events:roster')
            airport = self.get_optional_object(FlightAirportLocation, request.POST.get('airport_id'))
            form = FlightAirportLocationForm(request.POST, instance=airport)
            if form.is_valid():
                form.save()
                return redirect(f'{reverse("events:roster")}?section=airports')
            return render(request, 'events/roster.html', self.get_context(request, airport_form=form, editing_airport=airport))

        messages.error(request, 'Choose whether you are updating a pilot or a code.')
        return redirect('events:roster')

    def get_context(
        self,
        request,
        pilot_form=None,
        code_form=None,
        airspace_form=None,
        airspace_subselection_form=None,
        airport_form=None,
        editing_pilot=None,
        editing_code=None,
        editing_airspace=None,
        editing_subselection=None,
        editing_airport=None,
        qualification_form=None,
        editing_qualification=None,
        spins_form=None,
        editing_spins=None,
        scl_form=None,
        editing_scl=None,
        clearance_form=None,
        editing_clearance=None,
    ):
        if not editing_pilot:
            editing_pilot = self.get_optional_object(Pilot, request.GET.get('pilot'))
        if not editing_code:
            editing_code = self.get_optional_object(ScheduleCode, request.GET.get('code'))
        if not editing_airspace:
            editing_airspace = self.get_optional_object(ScheduleCode, request.GET.get('airspace'))
        if not editing_subselection:
            editing_subselection = self.get_optional_object(AirspaceSubSelection, request.GET.get('subselection'))
        if FlightAirportLocation and not editing_airport:
            editing_airport = self.get_optional_object(FlightAirportLocation, request.GET.get('airport'))
        if not editing_qualification and request.GET.get('qualification'):
            editing_qualification = get_object_or_404(PilotQualification, pk=request.GET['qualification'])
        if editing_spins is None and request.GET.get('spins'):
            editing_spins = get_object_or_404(SimulatorSpins, pk=request.GET['spins'], is_active=True)
        if editing_scl is None and request.GET.get('scl'):
            editing_scl = get_object_or_404(SCLConfiguration, pk=request.GET['scl'], is_active=True)
        if editing_clearance is None and request.GET.get('clearance'):
            editing_clearance = get_object_or_404(FlightClearance, pk=request.GET['clearance'], is_active=True)

        section = get_roster_section(request)
        code_type = SECTION_CODE_TYPES.get(section)
        code_section_active = is_code_roster_section(section)
        code_form = code_form or ScheduleCodeRosterForm(instance=editing_code, **get_code_form_kwargs(section))
        if section == 'notes' and not editing_code and request.GET.get('lane') in dict(ScheduleCode.NOTE_LANES):
            code_form.initial['note_lane'] = request.GET['lane']
        codes = ScheduleCode.objects.exclude(code_type=ScheduleCode.AIRSPACE)
        if section == 'duties':
            codes = ScheduleCode.objects.filter(code_type__in=DUTY_SNIV_CODE_TYPES)
        elif code_type:
            codes = ScheduleCode.objects.filter(code_type=code_type)
        elif section == 'codes':
            codes = ScheduleCode.objects.filter(code_type=ScheduleCode.EVENT)

        return {
            'spins_form': spins_form if spins_form is not None else SimulatorSpinsForm(instance=editing_spins),
            'scl_form': scl_form if scl_form is not None else SCLConfigurationForm(instance=editing_scl, prefix='scl'),
            'editing_scl': editing_scl,
            'scl_configurations': SCLConfiguration.objects.filter(is_active=True),
            'clearance_form': clearance_form if clearance_form is not None else FlightClearanceForm(instance=editing_clearance, prefix='clearance'),
            'editing_clearance': editing_clearance,
            'flight_clearances': FlightClearance.objects.filter(is_active=True),
            'editing_spins': editing_spins,
            'simulator_spins_options': SimulatorSpins.objects.filter(is_active=True),
            'pilot_form': pilot_form or PilotRosterForm(instance=editing_pilot),
            'qualification_form': qualification_form or PilotQualificationForm(instance=editing_qualification),
            'editing_qualification': editing_qualification,
            'pilot_qualifications': PilotQualification.objects.annotate(
                pilot_count=Count('pilots', filter=Q(pilots__is_active=True)),
            ).order_by('order', 'name', 'pk'),
            'code_form': code_form,
            'airspace_form': airspace_form or AirspaceRosterForm(instance=editing_airspace),
            'airspace_subselection_form': airspace_subselection_form or AirspaceSubSelectionForm(instance=editing_subselection),
            'airport_form': airport_form or FlightAirportLocationForm(instance=editing_airport),
            'editing_pilot': editing_pilot,
            'editing_code': editing_code,
            'editing_airspace': editing_airspace,
            'editing_subselection': editing_subselection,
            'editing_airport': editing_airport,
            'pilots': Pilot.objects.select_related('qualification').filter(is_active=True),
            'active_section': section,
            'code_section_active': code_section_active,
            'code_section_label': get_code_section_label(section, code_type),
            'code_section_item_label': get_code_section_item_label(section, code_type),
            'code_section_uses_title': code_section_uses_title(section, code_type),
            'code_section_is_s_shop': code_type in S_SHOP_CODE_TYPE_VALUES if code_type else False,
            'codes': codes.filter(is_active=True),
            'airspaces': ScheduleCode.objects.filter(code_type=ScheduleCode.AIRSPACE, is_active=True),
            'airspace_subselections': AirspaceSubSelection.objects.select_related('airspace').filter(is_active=True, airspace__is_active=True),
            'flight_airports': FlightAirportLocation.objects.filter(is_active=True) if FlightAirportLocation else [],
        }

    @staticmethod
    def get_optional_object(model, raw_pk):
        if not raw_pk:
            return None
        try:
            return model.objects.get(pk=raw_pk)
        except (model.DoesNotExist, TypeError, ValueError):
            return None


def get_roster_section(request):
    section = request.GET.get('section') or request.POST.get('section') or 'pilots'
    return section if section in ROSTER_SECTIONS else 'pilots'


def get_roster_section_url(section):
    section = section if section in ROSTER_SECTIONS else 'pilots'
    return f'{reverse("events:roster")}?section={section}'


def get_roster_section_for_code(code):
    if code.code_type == ScheduleCode.NOTE:
        return 'notes'
    if code.code_type == ScheduleCode.AIRSPACE:
        return 'airspace'
    if code.code_type == ScheduleCode.SIMULATOR:
        return 'simulators'
    if code.code_type == ScheduleCode.DUTY:
        return 'duties'
    if code.code_type == ScheduleCode.SNIV:
        return 'snivs'
    if code.code_type == ScheduleCode.MX:
        return 'mx'
    if code.code_type in S_SHOP_CODE_TYPE_VALUES:
        return get_s_shop_section_for_code_type(code.code_type)
    return 'codes'


@method_decorator(require_POST, name='dispatch')
class PilotRosterRemoveView(LoginRequiredMixin, View):
    def post(self, request, pk, *args, **kwargs):
        if not can_manage_unit(request.user):
            messages.error(request, 'Only admins can edit the pilot roster.')
            return redirect('events:home')

        pilot = get_object_or_404(Pilot, pk=pk)
        pilot.is_active = False
        pilot.save(update_fields=['is_active'])
        return redirect(get_roster_section_url('pilots'))


@method_decorator(require_POST, name='dispatch')
class CodeRosterRemoveView(LoginRequiredMixin, View):
    def post(self, request, pk, *args, **kwargs):
        if not can_manage_unit(request.user):
            messages.error(request, 'Only admins can edit the code roster.')
            return redirect('events:home')

        code = get_object_or_404(ScheduleCode, pk=pk)
        section = request.POST.get('section') if request.POST.get('section') in ROSTER_SECTIONS else ''
        section = section or get_roster_section_for_code(code)
        code.is_active = False
        code.save(update_fields=['is_active'])
        return redirect(get_roster_section_url(section))


@method_decorator(require_POST, name='dispatch')
class AirspaceSubSelectionRemoveView(LoginRequiredMixin, View):
    def post(self, request, pk, *args, **kwargs):
        if not can_manage_unit(request.user):
            messages.error(request, 'Only admins can edit airspace sub selections.')
            return redirect('events:home')

        subselection = get_object_or_404(AirspaceSubSelection, pk=pk)
        section = request.POST.get('section') if request.POST.get('section') in ROSTER_SECTIONS else ''
        subselection.is_active = False
        subselection.save(update_fields=['is_active'])
        if section == 'airspace_options':
            return redirect(get_roster_section_url('airspace_options'))
        return redirect(f'{reverse("events:roster")}?section=airspace&airspace={subselection.airspace_id}')


class ExternalAgencyManageView(LoginRequiredMixin, View):
    def get(self, request, *args, **kwargs):
        if not can_manage_unit(request.user):
            messages.error(request, 'Only admins can edit external agencies.')
            return redirect('events:home')

        return render(request, 'events/external_agencies.html', self.get_context(request))

    def post(self, request, *args, **kwargs):
        if not can_manage_unit(request.user):
            messages.error(request, 'Only admins can edit external agencies.')
            return redirect('events:home')

        form_type = request.POST.get('form_type')
        if form_type == 'agency':
            agency = get_optional_model(ExternalAgency, request.POST.get('agency_id'))
            form = ExternalAgencyForm(request.POST, instance=agency)
            if form.is_valid():
                agency = form.save()
                return redirect(f'{reverse("events:external-agencies")}?section=agencies&shop={agency.shop}')
            return render(request, 'events/external_agencies.html', self.get_context(request, agency_form=form, editing_agency=agency))

        if form_type == 'status':
            status = get_optional_model(ExternalAgencyStatus, request.POST.get('status_id'))
            form = ExternalAgencyStatusForm(request.POST, instance=status)
            if form.is_valid():
                form.save()
                return redirect('events:external-agencies')
            return render(request, 'events/external_agencies.html', self.get_context(request, status_form=form, editing_status=status))

        messages.error(request, 'Choose whether you are saving an agency or a status.')
        return redirect('events:external-agencies')

    def get_context(self, request, agency_form=None, status_form=None, editing_agency=None, editing_status=None):
        if not editing_agency:
            editing_agency = get_optional_model(ExternalAgency, request.GET.get('agency'))
        if not editing_status:
            editing_status = get_optional_model(ExternalAgencyStatus, request.GET.get('status'))

        section = request.GET.get('section') or request.POST.get('section') or 'agencies'
        if section not in ('agencies', 'statuses'):
            section = 'agencies'
        active_shop = (
            request.GET.get('shop')
            or request.POST.get('shop')
            or (editing_agency.shop if editing_agency else '')
            or ExternalAgency.SHOP_S3
        )
        if active_shop not in {ExternalAgency.SHOP_S3, ExternalAgency.SHOP_S4}:
            active_shop = ExternalAgency.SHOP_S3
        shop_labels = dict(ExternalAgency.SHOP_CHOICES)
        if not agency_form:
            agency_form = ExternalAgencyForm(instance=editing_agency, initial={'shop': active_shop})
        return {
            'agency_form': agency_form,
            'status_form': status_form or ExternalAgencyStatusForm(instance=editing_status),
            'editing_agency': editing_agency,
            'editing_status': editing_status,
            'agencies': get_external_agencies_for_shop(active_shop),
            'statuses': get_external_agency_statuses(),
            'active_section': section,
            'active_shop': active_shop,
            'active_shop_label': shop_labels.get(active_shop, 'S-3'),
            's3_shop': ExternalAgency.SHOP_S3,
            's4_shop': ExternalAgency.SHOP_S4,
        }


@method_decorator(require_POST, name='dispatch')
class ExternalAgencyRemoveView(LoginRequiredMixin, View):
    def post(self, request, pk, *args, **kwargs):
        if not can_manage_unit(request.user):
            messages.error(request, 'Only admins can edit external agencies.')
            return redirect('events:home')

        agency = get_object_or_404(ExternalAgency, pk=pk)
        agency.is_active = False
        agency.save(update_fields=['is_active'])
        return redirect(f'{reverse("events:external-agencies")}?section=agencies&shop={agency.shop}')


@method_decorator(require_POST, name='dispatch')
class ExternalAgencyStatusRemoveView(LoginRequiredMixin, View):
    def post(self, request, pk, *args, **kwargs):
        if not can_manage_unit(request.user):
            messages.error(request, 'Only admins can edit external agency statuses.')
            return redirect('events:home')

        status = get_object_or_404(ExternalAgencyStatus, pk=pk)
        status.is_active = False
        status.save(update_fields=['is_active'])
        return redirect('events:external-agencies')


class EventEditView(LoginRequiredMixin, View):
    def get(self, request, pk, *args, **kwargs):
        if not can_manage_unit(request.user):
            messages.error(request, 'Only admins can edit events.')
            return redirect('events:home')

        event = get_object_or_404(Event, pk=pk)
        return render(request, 'events/event_form.html', {
            'form': EventForm(instance=event),
            'event': event,
        })

    def post(self, request, pk, *args, **kwargs):
        if not can_manage_unit(request.user):
            messages.error(request, 'Only admins can edit events.')
            return redirect('events:home')

        event = get_object_or_404(Event, pk=pk)
        form = EventForm(request.POST, instance=event)
        if form.is_valid():
            event = form.save(commit=False)
            if not event.is_over():
                event.is_archived = False
                event.archived_at = None
            event.save()
            return redirect('events:home')

        return render(request, 'events/event_form.html', {
            'form': form,
            'event': event,
        })


class EventDeleteView(LoginRequiredMixin, View):
    def post(self, request, pk, *args, **kwargs):
        if not can_manage_unit(request.user):
            messages.error(request, 'Only admins can delete events.')
            return redirect('events:home')

        event = Event.objects.filter(pk=pk).first()
        if event:
            event.delete()
        else:
            messages.error(request, 'Event was not found.')

        return redirect('events:home')


class EventCreateView(LoginRequiredMixin, View):
    def get(self, request, *args, **kwargs):
        if not can_manage_unit(request.user):
            messages.error(request, 'Only admins can create events.')
            return redirect('events:home')

        return render(request, 'events/event_form.html', {'form': EventForm()})

    def post(self, request, *args, **kwargs):
        if not can_manage_unit(request.user):
            messages.error(request, 'Only admins can create events.')
            return redirect('events:home')

        form = EventForm(request.POST)
        if form.is_valid():
            event = form.save(commit=False)
            event.created_by = request.user
            event.is_archived = event.is_over()
            if event.is_archived:
                event.archived_at = timezone.now()
            event.save()
            return redirect('events:home')

        return render(request, 'events/event_form.html', {'form': form})
