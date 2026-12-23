import io
import math
import re
import zipfile
from datetime import datetime, time, timedelta
from xml.sax.saxutils import escape

from django.utils import timezone

from .models import DefaultMeeting, FlightAirportLocation, MonthlyFlightFlow, ScheduleAssignment, ScheduleCode, WorkingFlightScheduleCell, flight_code_sort_key
from .units import current_unit
from .sbtp import format_sbtp_minutes


PAGE_WIDTH = 12240
PAGE_HEIGHT = 15840
PAGE_MARGIN = 360
TABLE_WIDTH = PAGE_WIDTH - (PAGE_MARGIN * 2)
SCHEDULE_START_HOUR = 5
LEAD_REHACK_CODE_PREFIX = 'LEAD_REHACK_CODE:'
FLIGHT_HEADERS = ['EVENT', 'C/S', 'BRF', 'ETD/ETA', 'ICAO/ICAO', '', 'CREW', 'T&R', 'TMR', 'MSN', 'SBTP', 'CLNC', 'TAC', 'NOTES', 'ORD', 'RANGE']
FLIGHT_WIDTHS = [600, 800, 500, 900, 1000, 350, 1000, 1050, 500, 500, 500, 500, 500, 1670, 500, 650]
SIMULATOR_HEADERS = ['EVENT', 'DEVICE', 'BRF', 'ETD/ETA', 'CREW', 'T&R', 'TMR', 'MSN', 'SBTP', 'SPINS', 'CONSOLE', 'NOTES']
SIMULATOR_WIDTHS = [600, 800, 500, 900, 1200, 700, 500, 700, 600, 1400, 1200, 2420]
ENVIRONMENTAL_HEADERS = ['ICAO', 'BMCT', 'BMNT', 'SR / SS', 'MR / MS', 'ILLUM', 'EENT', 'EECT', 'HLL', 'LLL']
ENVIRONMENTAL_WIDTHS = [1200, 1100, 1100, 1400, 1400, 1000, 1100, 1100, 1060, 1060]


def build_daily_schedule_docx(selected_date, assignments, meetings):
    document_xml = build_document_xml(selected_date, assignments, meetings)
    files = {
        '[Content_Types].xml': content_types_xml(),
        '_rels/.rels': package_rels_xml(),
        'docProps/app.xml': app_xml(),
        'docProps/core.xml': core_xml(),
        'word/_rels/document.xml.rels': document_rels_xml(),
        'word/document.xml': document_xml,
        'word/styles.xml': styles_xml(),
        'word/settings.xml': settings_xml(),
    }

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as package:
        for path, content in files.items():
            package.writestr(path, content)
    buffer.seek(0)
    return buffer.getvalue()


def build_document_xml(selected_date, assignments, meetings):
    assignments = sorted(assignments, key=lambda item: (visible_start_time(item, selected_date), item.lane, item.id))
    meeting_override_ids = get_meeting_override_ids(assignments)
    recurring_meetings = [
        meeting for meeting in meetings
        if meeting.applies_to(selected_date) and meeting.id not in meeting_override_ids
    ]

    parts = [
        xml_header(),
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">',
        '<w:body>',
        paragraph('CUI', align='center', bold=True, size=18, after=120),
        paragraph('UNITED STATES MARINE CORPS', align='center', bold=True, size=14, after=0),
        paragraph(current_unit().full_name, align='center', bold=True, size=14, after=0),
        paragraph('MARINE AIRCRAFT GROUP 12', align='center', bold=True, size=12, after=0),
        paragraph('1ST MARINE AIRCRAFT WING, FMF', align='center', bold=True, size=12, after=0),
        paragraph('FPO, AP 96310-9001', align='center', size=11, after=160),
        paragraph(selected_date.strftime('%A, %B %d, %Y'), align='center', bold=True, size=13, after=100),
    ]

    parts.extend(build_header_tables(selected_date, assignments))
    parts.extend(build_assignment_section(
        'FLIGHTS',
        build_flight_rows(assignments, selected_date),
        FLIGHT_HEADERS,
        FLIGHT_WIDTHS,
    ))
    parts.append(build_flight_notes_columns(assignments, selected_date))
    parts.extend(build_assignment_section(
        'SIMULATORS',
        build_simulator_rows(assignments, selected_date),
        SIMULATOR_HEADERS,
        SIMULATOR_WIDTHS,
    ))
    parts.extend(build_assignment_section(
        'MEETINGS',
        build_meeting_rows(assignments, recurring_meetings, selected_date),
        ['TIME', 'DESCRIPTION', 'LOCATION', 'PERSONNEL', 'POC'],
        [1500, 3000, 2200, 2600, 2220],
    ))
    parts.extend(build_assignment_section('ENVIRONMENTAL DATA', build_environmental_rows(assignments),
                                          ENVIRONMENTAL_HEADERS, ENVIRONMENTAL_WIDTHS))

    parts.extend([
        paragraph('CUI', align='center', bold=True, size=18, before=160),
        section_properties(),
        '</w:body>',
        '</w:document>',
    ])
    return ''.join(parts)


def build_header_tables(selected_date, assignments):
    airports = sorted(get_used_airports(assignments))
    airfield_rows = [['NAME', 'DETAILS']]
    if airports:
        lookup = {airport.icao.upper(): airport.name for airport in FlightAirportLocation.objects.filter(icao__in=airports)}
        for airport in airports:
            airfield_rows.append([airport, lookup.get(airport, '')])
    else:
        airfield_rows.append(['', ''])

    flow_rows = [['FLOW', 'TIME', 'WAVE PLAN', 'NOTES']]
    flows = MonthlyFlightFlow.objects.filter(
        flow_date=selected_date,
        node_type=MonthlyFlightFlow.FLIGHT_WINDOW,
    ).order_by('start_time', 'order')
    for flow in flows:
        flow_rows.append([
            flow.title,
            time_range(flow.start_time, flow.end_time),
            flow.wave_plan,
            flow.notes,
        ])
    if len(flow_rows) == 1:
        flow_rows.append(['', '', '', ''])

    duty_rows = [['TYPE', 'NAME', 'CODE', 'TIME', 'NOTES']] + (build_duty_rows(assignments, selected_date) or [[''] * 5])
    return [header_table([
        ('DUTIES AND SNIVS', table(duty_rows, [500, 900, 450, 800, 650], font_size=6.5), 3300),
        ('', '', 240),
        ('AIRFIELD DATA', table(airfield_rows, [700, 2000], font_size=6.5), 2700),
        ('', '', 240),
        ('PLANNED FLOW', table(flow_rows, [1000, 900, 1300, 1840], font_size=6.5), 5040),
    ])]


def header_table(columns):
    cells = []
    for title, content, width in columns:
        heading = paragraph(title, align='center', bold=True, size=8, after=20) if title else ''
        cells.append(f'<w:tc><w:tcPr><w:tcW w:w="{width}" w:type="dxa"/><w:vAlign w:val="top"/></w:tcPr>'
                     + heading + content + paragraph('', size=1, after=0) + '</w:tc>')
    grid = ''.join(f'<w:gridCol w:w="{width}"/>' for _title, _content, width in columns)
    borders = ''.join(f'<w:{edge} w:val="nil"/>' for edge in ('top', 'left', 'bottom', 'right', 'insideH', 'insideV'))
    return (f'<w:tbl><w:tblPr><w:tblW w:w="{TABLE_WIDTH}" w:type="dxa"/><w:tblLayout w:type="fixed"/>'
            f'<w:tblBorders>{borders}</w:tblBorders><w:tblCellMar>'
            '<w:top w:w="0" w:type="dxa"/><w:left w:w="0" w:type="dxa"/>'
            '<w:bottom w:w="0" w:type="dxa"/><w:right w:w="0" w:type="dxa"/>'
            f'</w:tblCellMar></w:tblPr><w:tblGrid>{grid}</w:tblGrid><w:tr>{"".join(cells)}</w:tr></w:tbl>')


def build_assignment_section(title, rows, headers, widths):
    body_rows = [headers] + (rows or [['-' for _header in headers]])
    return [
        paragraph(title, align='center', bold=True, size=9, before=120, after=0),
        table(body_rows, widths, font_size=7),
    ]


def build_duty_rows(assignments, selected_date):
    rows = []
    for assignment in assignments:
        if assignment.lane != ScheduleAssignment.PLANNED_FLOW:
            continue
        code_type = assignment.code.code_type if assignment.code else ''
        if code_type not in (ScheduleCode.DUTY, ScheduleCode.SNIV):
            continue
        rows.append([
            'SNIV' if code_type == ScheduleCode.SNIV else 'DUTY',
            people_for_assignment(assignment) or assignment.display_title,
            code_label(assignment),
            assignment_time_range(assignment, selected_date),
            clean_notes(assignment.notes),
        ])
    return rows


def build_airspace_rows(assignments, selected_date):
    rows = []
    for assignment in assignments:
        code_type = assignment.code.code_type if assignment.code else ''
        if assignment.lane != ScheduleAssignment.AIRSPACE and code_type != ScheduleCode.AIRSPACE:
            continue
        options = list(assignment.airspace_subselections.all())
        option_text = ', '.join(option.name for option in options)
        if not option_text and assignment.airspace_subselection:
            option_text = assignment.airspace_subselection.name
        status = dict(ScheduleAssignment.AIRSPACE_STATUS_CHOICES).get(assignment.airspace_status, '')
        rows.append([
            assignment.code.label if assignment.code else assignment.display_title,
            option_text,
            '' if status == 'Unreserved' else status,
            assignment_time_range(assignment, selected_date),
            clean_notes(assignment.notes),
        ])
    return rows


def build_flight_rows(assignments, selected_date):
    flight_assignments = [
        assignment for assignment in assignments
        if is_export_flight(assignment)
    ]
    _notes, range_references = build_range_notes(assignments, selected_date)
    _flight_notes, flight_note_references = build_flight_notes(assignments, selected_date)
    rows = []
    for entry in build_flight_row_entries(flight_assignments):
        assignment = entry['assignment']
        code = assignment.code
        start, end = assignment_datetimes(assignment)
        sbtp = format_sbtp_minutes((end - start).total_seconds() / 60)
        rows.append([
            entry['event_label'],
            'PROFN' + entry['event_label'].replace('-', ''),
            brief_time_for_assignment(assignment),
            assignment_time_range(assignment, selected_date).replace('-', '/'),
            route_for_assignment(assignment),
            '',
            people_for_assignment(assignment),
            flight_code_label(assignment),
            code.tmr if code else '',
            code.stage if code else '',
            sbtp,
            '',
            code.ip if code else '',
            ', '.join(str(number) for number in flight_note_references.get(assignment.pk, [])),
            ', '.join(configuration.code for configuration in assignment.get_assigned_scls()),
            ', '.join(str(number) for number in range_references.get(assignment.group_key, [])),
        ])
    return rows


def is_export_flight(assignment):
    first_note_line = [line.strip() for line in (assignment.notes or '').splitlines()[:1]]
    return (assignment.lane == ScheduleAssignment.FLIGHTS and not assignment.external_agency_id
            and first_note_line != ['[NOTE_NODE]'] and (assignment.title or '').strip().lower() != 'notes'
            and (not assignment.code_id or assignment.code.code_type == ScheduleCode.EVENT))


def brief_time_for_assignment(assignment):
    hours = assignment.brief_hours_override
    if hours is None:
        hours = assignment.code.brief_hours if assignment.code else 0
    if not hours:
        return ''
    start, _end = assignment_datetimes(assignment)
    return (start - timedelta(minutes=math.ceil(float(hours) * 4) * 15)).strftime('%H%M')


def build_range_notes(assignments, selected_date):
    flight_groups = {item.group_key for item in assignments if item.group_key and is_export_flight(item)}
    notes, references = [], {}
    seen = set()
    for item in sorted(assignments, key=lambda node: (visible_start_time(node, selected_date), node.id)):
        if (item.id in seen or item.group_key not in flight_groups or item.lane != ScheduleAssignment.AIRSPACE
                or not item.code or item.code.code_type != ScheduleCode.AIRSPACE):
            continue
        seen.add(item.id)
        options = list(item.airspace_subselections.all())
        if not options and item.airspace_subselection:
            options = [item.airspace_subselection]
        title = ', '.join([item.code.code or item.code.label] + [option.name for option in options])
        number = len(notes) + 1
        note = f'{number}. {title}: {assignment_time_range(item, selected_date)}'
        if clean_notes(item.notes):
            note += '\n' + clean_notes(item.notes)
        notes.append(note)
        references.setdefault(item.group_key, []).append(number)
    return notes, references


def build_flight_row_entries(assignments):
    flight_groups = sorted(
        group_assignments(assignments),
        key=lambda group: (
            min(assignment_datetimes(assignment)[0] for assignment in group),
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


def build_flight_notes(assignments, selected_date):
    flights = [item for item in assignments if is_export_flight(item) and item.schedule_date == selected_date]
    groups = {}
    for flight in flights:
        if flight.group_key:
            groups.setdefault(flight.group_key, []).append(flight.pk)
    notes, references, seen = [], {}, set()
    for item in sorted(assignments, key=lambda node: (node.schedule_date, node.start_time, node.pk)):
        if (item.pk in seen or item.schedule_date != selected_date or item.lane != ScheduleAssignment.FLIGHTS
            or item.group_key not in groups or not is_export_note(item)):
            continue
        seen.add(item.pk)
        lines = (item.notes or '').splitlines()
        text = '\n'.join(lines[1:] if lines and lines[0].strip() == '[NOTE_NODE]' else lines).strip()
        if not text:
            continue
        number = len(notes) + 1
        notes.append(f'{number}. {text}')
        for pk in groups[item.group_key]:
            references.setdefault(pk, []).append(number)
    edits = {(item.row_key, item.field_name): item.value for item in WorkingFlightScheduleCell.objects.filter(
        schedule_date=selected_date, section=WorkingFlightScheduleCell.FLIGHTS, field_name='notes')}
    by_text = {}
    for flight in sorted(flights, key=lambda item: (item.start_time, item.group_order, item.pk)):
        key = (f'flight-{flight.pk}', 'notes')
        text = edits[key].strip() if key in edits else clean_notes(flight.notes) or (clean_notes(flight.code.notes) if flight.code else '')
        if text:
            if text not in by_text:
                by_text[text] = len(notes) + 1
                notes.append(f'{by_text[text]}. {text}')
            references.setdefault(flight.pk, []).append(by_text[text])
    daily = WorkingFlightScheduleCell.objects.filter(schedule_date=selected_date, section=WorkingFlightScheduleCell.PERFORMANCE,
                                                    row_key='daily', field_name='flight_notes').first()
    if daily and daily.value.strip():
        notes.append(f'{len(notes) + 1}. {daily.value.strip()}')
    return notes, references


def build_ordnance_notes(assignments):
    codes = set()
    for item in assignments:
        if is_export_flight(item):
            for configuration in item.get_assigned_scls():
                codes.update(code.strip() for code in re.split(r'[/,]', configuration.code) if code.strip())
    return [f'{number}. {code}' for number, code in enumerate(sorted(codes, key=flight_code_sort_key), start=1)]


def build_flight_notes_columns(assignments, selected_date):
    flight_notes, _flight_references = build_flight_notes(assignments, selected_date)
    range_notes, _range_references = build_range_notes(assignments, selected_date)
    columns = [('FLIGHT NOTES', flight_notes), ('ORDNANCE NOTES', build_ordnance_notes(assignments)), ('RANGE NOTES', range_notes)]
    width = TABLE_WIDTH // 3
    cells = []
    for heading, notes in columns:
        content = paragraph(heading, bold=True, size=9, before=100, after=20)
        content += ''.join(paragraph(note, size=7, after=20) for note in notes)
        cells.append(f'<w:tc><w:tcPr><w:tcW w:w="{width}" w:type="dxa"/><w:vAlign w:val="top"/></w:tcPr>{content}</w:tc>')
    grid = ''.join(f'<w:gridCol w:w="{width}"/>' for _ in columns)
    borders = ''.join(f'<w:{edge} w:val="nil"/>' for edge in ('top', 'left', 'bottom', 'right', 'insideH', 'insideV'))
    return (f'<w:tbl><w:tblPr><w:tblW w:w="{TABLE_WIDTH}" w:type="dxa"/><w:tblLayout w:type="fixed"/>'
            f'<w:tblBorders>{borders}</w:tblBorders><w:tblCellMar><w:left w:w="60" w:type="dxa"/>'
            '<w:right w:w="60" w:type="dxa"/></w:tblCellMar></w:tblPr>'
            f'<w:tblGrid>{grid}</w:tblGrid><w:tr>{"".join(cells)}</w:tr></w:tbl>')


def build_environmental_rows(assignments):
    airports = []
    for item in assignments:
        if not is_export_flight(item):
            continue
        for airport in (item.departure_airport, item.arrival_airport):
            value = (airport or '').strip().upper()
            if value and value not in airports:
                airports.append(value)
    return [[airport, *[''] * (len(ENVIRONMENTAL_HEADERS) - 1)] for airport in airports] or [[''] * len(ENVIRONMENTAL_HEADERS)]


def is_export_note(assignment):
    first_line = (assignment.notes or '').splitlines()[:1]
    return (bool(first_line and first_line[0].strip() == '[NOTE_NODE]')
            or (assignment.title or '').strip().lower() == 'notes')


def build_simulator_rows(assignments, selected_date):
    sim_assignments = [
        assignment for assignment in assignments
        if assignment.lane == ScheduleAssignment.SIMULATOR and not is_export_note(assignment)
        and not assignment.external_agency_id and (not assignment.code_id or assignment.code.code_type == ScheduleCode.SIMULATOR)
    ]
    rows = []
    for entry in build_flight_row_entries(sim_assignments):
        item = entry['assignment']
        code = item.code
        start, end = assignment_datetimes(item)
        rows.append([
            entry['event_label'],
            code.device if code else '',
            brief_time_for_assignment(item),
            f'{start:%H%M}/{end:%H%M}',
            people_for_assignment(item),
            code.code if code else '',
            code.tmr if code else '',
            (code.stage or code.event) if code else '',
            '1/' + format_sbtp_minutes((end - start).total_seconds() / 60),
            item.simulator_spins.title if item.simulator_spins_id else '',
            item.simulator_console_operator.name if item.simulator_console_operator_id else 'CIP',
            clean_notes(item.notes) or (clean_notes(code.notes) if code else ''),
        ])
    return rows


def build_meeting_rows(assignments, recurring_meetings, selected_date):
    rows = []
    meeting_assignments = [
        assignment for assignment in assignments
        if assignment.lane == ScheduleAssignment.MEETING
    ]
    templates = {item.pk: item for item in DefaultMeeting.objects.filter(pk__in=get_meeting_override_ids(meeting_assignments))}
    for assignment in meeting_assignments:
        override_ids = get_meeting_override_ids([assignment])
        template = templates.get(next(iter(override_ids), None))
        rows.append([
            assignment_time_range(assignment, selected_date),
            assignment.display_title,
            assignment.departure_airport or assignment.arrival_airport,
            assignment.meeting_attendees or (template.attendees if template else '') or people_for_assignment(assignment),
            assignment.meeting_poc or (template.poc if template else ''),
        ])
    for meeting in recurring_meetings:
        rows.append([
            time_range(meeting.start_time, meeting.end_time),
            meeting.title,
            '',
            meeting.attendees,
            meeting.poc,
        ])
    return sorted(rows, key=lambda row: row[0])


def group_assignments(assignments):
    groups = {}
    for assignment in assignments:
        key = assignment.group_key or f'assignment-{assignment.id}'
        groups.setdefault(key, []).append(assignment)
    return sorted(
        [sorted(group, key=lambda item: (item.group_order, item.id)) for group in groups.values()],
        key=lambda group: visible_start_time(group[0], group[0].schedule_date),
    )


def people_for_group(group):
    names = []
    for assignment in group:
        for pilot in (assignment.secondary_pilot, assignment.pilot):
            if pilot and pilot.name not in names:
                names.append(pilot.name)
    return ', '.join(names)


def people_for_assignment(assignment):
    names = []
    for pilot in (assignment.secondary_pilot, assignment.pilot):
        if pilot and pilot.name not in names:
            names.append(pilot.name)
    return ', '.join(names)


def route_for_group(group):
    departures = []
    arrivals = []
    for assignment in group:
        if assignment.departure_airport and assignment.departure_airport not in departures:
            departures.append(assignment.departure_airport)
        if assignment.arrival_airport and assignment.arrival_airport not in arrivals:
            arrivals.append(assignment.arrival_airport)
    if departures or arrivals:
        return f'{"/".join(departures) or "-"} / {"/".join(arrivals) or "-"}'
    return ''


def route_for_assignment(assignment):
    if assignment.departure_airport or assignment.arrival_airport:
        return f'{assignment.departure_airport or "-"} / {assignment.arrival_airport or "-"}'
    return ''


def airspace_for_assignment(assignment):
    names = []
    if assignment.code and assignment.code.code_type == ScheduleCode.AIRSPACE:
        label = assignment.code.label or assignment.code.code
        if label not in names:
            names.append(label)
    for option in assignment.airspace_subselections.all():
        if option.name not in names:
            names.append(option.name)
    if not names and assignment.airspace_subselection:
        names.append(assignment.airspace_subselection.name)
    return ', '.join(names)


def airspace_for_group(group):
    names = []
    for assignment in group:
        if assignment.code and assignment.code.code_type == ScheduleCode.AIRSPACE:
            label = assignment.code.label or assignment.code.code
            if label not in names:
                names.append(label)
        for option in assignment.airspace_subselections.all():
            if option.name not in names:
                names.append(option.name)
    return ', '.join(names)


def notes_for_group(group):
    notes = []
    for assignment in group:
        note = clean_notes(assignment.notes)
        if note and note not in notes:
            notes.append(note)
    return ' | '.join(notes)


def flight_code_label(assignment):
    codes = [code.code for code in assignment.get_assigned_codes() if code.code_type == ScheduleCode.EVENT]
    lead_code = lead_rehack_code_for_assignment(assignment)
    if lead_code:
        codes.append(lead_code)
    return ', '.join(sorted(set(codes), key=flight_code_sort_key))


def code_label(assignment):
    if assignment.lane == ScheduleAssignment.FLIGHTS and not assignment.external_agency_id:
        flight_codes = flight_code_label(assignment)
        if flight_codes:
            return flight_codes
    labels = []
    if assignment.code:
        if assignment.code.code:
            labels.append(assignment.code.code)
        elif assignment.code.label:
            labels.append(assignment.code.label)
    if assignment.external_agency:
        labels.append(assignment.external_agency.name)
    if not labels:
        labels.append(assignment.display_title)
    lead_rehack_code = lead_rehack_code_for_assignment(assignment)
    if lead_rehack_code and lead_rehack_code not in labels:
        labels.append(lead_rehack_code)
    return ' / '.join(labels)


def lead_rehack_code_for_assignment(assignment):
    for line in (assignment.notes or '').splitlines():
        line = line.strip()
        if line.startswith(LEAD_REHACK_CODE_PREFIX):
            return line[len(LEAD_REHACK_CODE_PREFIX):].strip()
    return ''


def get_used_airports(assignments):
    airports = set()
    for assignment in assignments:
        for airport in (assignment.departure_airport, assignment.arrival_airport):
            if airport:
                airports.add(airport.upper())
    return airports


def get_meeting_override_ids(assignments):
    override_ids = set()
    prefix = 'recurring_meeting_override:'
    for assignment in assignments:
        notes = assignment.notes or ''
        if notes.startswith(prefix):
            raw_id = notes[len(prefix):].split('\n', 1)[0].strip()
            if raw_id.isdigit():
                override_ids.add(int(raw_id))
    return override_ids


def assignment_time_range(assignment, selected_date):
    start_text = visible_start_time(assignment, selected_date).strftime('%H%M')
    end_text = visible_end_time(assignment, selected_date).strftime('%H%M')
    return f'{start_text}-{end_text}'


def group_time_range(group, selected_date):
    starts = [visible_start_time(assignment, selected_date) for assignment in group]
    ends = [visible_end_time(assignment, selected_date) for assignment in group]
    return f'{min(starts).strftime("%H%M")}-{max(ends).strftime("%H%M")}'


def visible_start_time(assignment, selected_date):
    start_dt, end_dt = assignment_datetimes(assignment)
    day_start = datetime.combine(selected_date, time(SCHEDULE_START_HOUR, 0))
    day_end = datetime.combine(selected_date + timedelta(days=1), time(0, 0))
    if end_dt <= day_start or start_dt >= day_end:
        return assignment.start_time
    return max(start_dt, day_start).time()


def visible_end_time(assignment, selected_date):
    start_dt, end_dt = assignment_datetimes(assignment)
    day_start = datetime.combine(selected_date, time(SCHEDULE_START_HOUR, 0))
    day_end = datetime.combine(selected_date + timedelta(days=1), time(0, 0))
    if end_dt <= day_start or start_dt >= day_end:
        return assignment.end_time
    return min(end_dt, day_end).time()


def assignment_datetimes(assignment):
    start_dt = datetime.combine(assignment.schedule_date, assignment.start_time)
    end_dt = datetime.combine(assignment.schedule_date, assignment.end_time)
    if end_dt <= start_dt:
        end_dt += timedelta(days=1)
    return start_dt, end_dt


def time_range(start_time, end_time):
    return f'{start_time.strftime("%H%M")}-{end_time.strftime("%H%M")}'


def clean_notes(notes):
    if not notes:
        return ''
    hidden_prefixes = ('recurring_meeting_override:', 'MONTHLY_EXTERNAL_FLOW:', 'ROSTER_EVENT:', LEAD_REHACK_CODE_PREFIX)
    lines = [
        line.strip() for line in notes.splitlines()
        if line.strip() and not any(line.strip().startswith(prefix) for prefix in hidden_prefixes)
    ]
    return ' | '.join(lines)


def paragraph(text, align='left', bold=False, size=10, before=0, after=40):
    ppr = f'<w:pPr><w:jc w:val="{align}"/><w:spacing w:before="{before}" w:after="{after}"/></w:pPr>'
    return f'<w:p>{ppr}{run(text, bold=bold, size=size)}</w:p>'


def run(text, bold=False, size=10):
    bold_xml = '<w:b/>' if bold else ''
    size_xml = int(size * 2)
    return (
        '<w:r>'
        f'<w:rPr>{bold_xml}<w:sz w:val="{size_xml}"/><w:szCs w:val="{size_xml}"/></w:rPr>'
        + '<w:br/>'.join(f'<w:t xml:space="preserve">{xml_escape(line)}</w:t>' for line in str(text or '').replace('\r\n', '\n').replace('\r', '\n').split('\n')) +
        '</w:r>'
    )


def table(rows, widths, font_size=7):
    width_xml = ''.join(f'<w:gridCol w:w="{width}"/>' for width in widths)
    row_xml = []
    for row_index, row in enumerate(rows):
        cells = []
        for cell_index, width in enumerate(widths):
            text = row[cell_index] if cell_index < len(row) else ''
            fill = 'D9D9D9' if row_index == 0 else 'FFFFFF'
            cells.append(table_cell(text, width, fill, bold=row_index == 0, font_size=font_size))
        header = '<w:tblHeader/><w:cantSplit/>' if row_index == 0 else ''
        row_xml.append(f'<w:tr><w:trPr>{header}</w:trPr>{"".join(cells)}</w:tr>')

    return (
        '<w:tbl>'
        '<w:tblPr>'
        f'<w:tblW w:w="{sum(widths)}" w:type="dxa"/>'
        '<w:tblLayout w:type="fixed"/>'
        '<w:tblBorders>'
        '<w:top w:val="single" w:sz="6" w:space="0" w:color="000000"/>'
        '<w:left w:val="single" w:sz="6" w:space="0" w:color="000000"/>'
        '<w:bottom w:val="single" w:sz="6" w:space="0" w:color="000000"/>'
        '<w:right w:val="single" w:sz="6" w:space="0" w:color="000000"/>'
        '<w:insideH w:val="single" w:sz="4" w:space="0" w:color="000000"/>'
        '<w:insideV w:val="single" w:sz="4" w:space="0" w:color="000000"/>'
        '</w:tblBorders>'
        '<w:tblCellMar>'
        '<w:top w:w="35" w:type="dxa"/><w:left w:w="35" w:type="dxa"/>'
        '<w:bottom w:w="35" w:type="dxa"/><w:right w:w="35" w:type="dxa"/>'
        '</w:tblCellMar>'
        '</w:tblPr>'
        f'<w:tblGrid>{width_xml}</w:tblGrid>'
        f'{"".join(row_xml)}'
        '</w:tbl>'
    )


def table_cell(text, width, fill, bold=False, font_size=7):
    return (
        '<w:tc>'
        f'<w:tcPr><w:tcW w:w="{width}" w:type="dxa"/><w:shd w:fill="{fill}"/><w:vAlign w:val="center"/></w:tcPr>'
        f'<w:p><w:pPr><w:jc w:val="center"/><w:spacing w:before="0" w:after="0"/></w:pPr>{run(text, bold=bold, size=font_size)}</w:p>'
        '</w:tc>'
    )


def section_properties():
    return (
        '<w:sectPr>'
        f'<w:pgSz w:w="{PAGE_WIDTH}" w:h="{PAGE_HEIGHT}"/>'
        f'<w:pgMar w:top="{PAGE_MARGIN}" w:right="{PAGE_MARGIN}" w:bottom="{PAGE_MARGIN}" w:left="{PAGE_MARGIN}" w:header="180" w:footer="180" w:gutter="0"/>'
        '</w:sectPr>'
    )


def xml_escape(value):
    return escape(str(value or ''))


def xml_header():
    return '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'


def content_types_xml():
    return (
        xml_header()
        + '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        + '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        + '<Default Extension="xml" ContentType="application/xml"/>'
        + '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        + '<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>'
        + '<Override PartName="/word/settings.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.settings+xml"/>'
        + '<Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>'
        + '<Override PartName="/docProps/app.xml" ContentType="application/vnd.openxmlformats-officedocument.extended-properties+xml"/>'
        + '</Types>'
    )


def package_rels_xml():
    return (
        xml_header()
        + '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        + '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
        + '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/>'
        + '<Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/extended-properties" Target="docProps/app.xml"/>'
        + '</Relationships>'
    )


def document_rels_xml():
    return (
        xml_header()
        + '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        + '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
        + '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/settings" Target="settings.xml"/>'
        + '</Relationships>'
    )


def styles_xml():
    return (
        xml_header()
        + '<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        + '<w:style w:type="paragraph" w:default="1" w:styleId="Normal">'
        + '<w:name w:val="Normal"/>'
        + '<w:rPr><w:rFonts w:ascii="Arial" w:hAnsi="Arial"/><w:sz w:val="18"/><w:szCs w:val="18"/></w:rPr>'
        + '</w:style>'
        + '</w:styles>'
    )


def settings_xml():
    return xml_header() + '<w:settings xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:zoom w:percent="100"/></w:settings>'


def core_xml():
    created = timezone.now().strftime('%Y-%m-%dT%H:%M:%SZ')
    return (
        xml_header()
        + '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
        + 'xmlns:dc="http://purl.org/dc/elements/1.1/" '
        + 'xmlns:dcterms="http://purl.org/dc/terms/" '
        + 'xmlns:dcmitype="http://purl.org/dc/dcmitype/" '
        + 'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
        + f'<dc:title>{current_unit().name} Daily Schedule</dc:title>'
        + '<dc:creator>The Bat Cave</dc:creator>'
        + f'<dcterms:created xsi:type="dcterms:W3CDTF">{created}</dcterms:created>'
        + f'<dcterms:modified xsi:type="dcterms:W3CDTF">{created}</dcterms:modified>'
        + '</cp:coreProperties>'
    )


def app_xml():
    return (
        xml_header()
        + '<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties" '
        + 'xmlns:vt="http://schemas.openxmlformats.org/officeDocument/2006/docPropsVTypes">'
        + '<Application>The Bat Cave</Application>'
        + '</Properties>'
    )
