from datetime import date, datetime, time, timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.db import IntegrityError
from django.test import TestCase
from django.urls import reverse

from accounts.models import UnitAdminAccess
from .models import Pilot, ScheduleAssignment, ScheduleCode, WorkingFlightScheduleCell
from .units import unit_scope


class FlightClipboardTests(TestCase):
    def setUp(self):
        self.admin = get_user_model().objects.create_superuser(username='flight-copy-admin')
        self.client.force_login(self.admin)
        self.day = date(2026, 10, 17)
        self.flight = ScheduleAssignment.objects.create(
            schedule_date=self.day, lane=ScheduleAssignment.FLIGHTS,
            start_time=time(8), end_time=time(10), title='Flight One', notes='Route notes',
            pilot=Pilot.objects.create(name='Pilot One', color='#aaaaaa'),
            code=ScheduleCode.objects.create(code='F1', label='Flight', code_type=ScheduleCode.EVENT),
            departure_airport='RJOI', arrival_airport='RODN',
            brief_hours_override=Decimal('1.5'), debrief_hours_override=Decimal('0.5'),
        )

    def copy(self, ids=None, namespace='events'):
        return self.client.post(reverse(f'{namespace}:schedule-copy-flights'), {
            'assignment_ids': ','.join(str(pk) for pk in (ids or [self.flight.pk])),
        })

    def paste(self, token, namespace='events', **extra):
        return self.client.post(reverse(f'{namespace}:schedule-paste-flights'), {
            'token': token, 'date': '2026-10-18', 'time': '11:00', **extra,
        })

    def test_single_flight_snapshots_all_details_and_leaves_original_untouched(self):
        original = ScheduleAssignment.objects.filter(pk=self.flight.pk).values().get()
        copied = self.copy()
        self.assertEqual(copied.status_code, 200)
        self.assertEqual(copied.json()['count'], 1)
        self.assertEqual(copied.json()['time'], '08:00')
        self.flight.notes = 'Changed after copy'
        self.flight.save()
        response = self.paste(copied.json()['token'])
        self.assertEqual(response.status_code, 200)
        clone = ScheduleAssignment.objects.get(pk=response.json()['items'][0]['id'])
        self.assertNotEqual(clone.pk, self.flight.pk)
        self.assertEqual(clone.schedule_date, date(2026, 10, 18))
        self.assertEqual((clone.start_time, clone.end_time), (time(11), time(13)))
        self.assertEqual(clone.created_by, self.admin)
        for name in ('pilot_id', 'secondary_pilot_id', 'code_id', 'departure_airport', 'arrival_airport',
                     'notes', 'title', 'brief_hours_override', 'debrief_hours_override'):
            self.assertEqual(getattr(clone, name), original[name], name)
        self.flight.refresh_from_db()
        self.assertEqual(self.flight.notes, 'Changed after copy')
        self.assertEqual((self.flight.schedule_date, self.flight.start_time, self.flight.end_time),
                         (self.day, time(8), time(10)))
        self.assertFalse(WorkingFlightScheduleCell.objects.exists())

    def test_group_copy_includes_flights_and_attached_mx_with_new_independent_groups(self):
        self.flight.group_key = 'original-group'
        self.flight.group_label = 'Section'
        self.flight.save()
        second = ScheduleAssignment.objects.create(
            schedule_date=self.day, lane=ScheduleAssignment.FLIGHTS,
            start_time=time(8, 30), end_time=time(10, 30), title='Flight Two',
            group_key=self.flight.group_key, group_order=1,
        )
        mx = ScheduleAssignment.objects.create(
            schedule_date=self.day, lane=ScheduleAssignment.MAINTENANCE,
            start_time=time(10, 30), end_time=time(12), group_key=self.flight.group_key,
            code=ScheduleCode.objects.create(code='MX', label='Inspection', code_type=ScheduleCode.MX),
        )
        originals = list(ScheduleAssignment.objects.order_by('pk').values())
        copied = self.copy().json()
        self.assertEqual(copied['count'], 2)
        first = self.paste(copied['token']).json()['items']
        next_copy = self.paste(copied['token']).json()['items']
        self.assertEqual(len(first), 3)
        first_keys = {item['group_key'] for item in first}
        self.assertEqual(len(first_keys), 1)
        self.assertNotIn(self.flight.group_key, first_keys)
        self.assertTrue(first_keys.isdisjoint({item['group_key'] for item in next_copy}))
        clone_second = ScheduleAssignment.objects.get(pk=next(item['id'] for item in first if item['raw_title'] == second.title))
        self.assertEqual((clone_second.start_time, clone_second.end_time), (time(11, 30), time(13, 30)))
        clone_mx = ScheduleAssignment.objects.get(pk=next(item['id'] for item in first if item['code_type'] == 'mx'))
        self.assertEqual((clone_mx.start_time, clone_mx.end_time), (time(13, 30), time(15)))
        self.assertEqual(clone_mx.code_id, mx.code_id)
        self.assertEqual(list(ScheduleAssignment.objects.filter(pk__in=[row['id'] for row in originals]).order_by('pk').values()), originals)

    def test_multiple_ungrouped_flights_keep_spacing_and_do_not_become_a_group(self):
        other = ScheduleAssignment.objects.create(
            schedule_date=self.day, lane=ScheduleAssignment.FLIGHTS, title='Later',
            start_time=time(10), end_time=time(11),
        )
        copied = self.copy([other.pk, self.flight.pk]).json()
        result = self.paste(copied['token']).json()
        self.assertEqual(len(result['items']), 2)
        self.assertTrue(all(not item['group_key'] for item in result['items']))
        self.assertEqual([item['start_value'] for item in result['items']], ['11:00', '13:00'])

    def test_one_hour_destination_preserves_single_flights_and_group_offsets_in_both_units(self):
        for slug, namespace in (('vmfa-242', 'events'), ('vmfa-121', 'vmfa-121')):
            for grouped in (False, True):
                with self.subTest(unit=slug, grouped=grouped), unit_scope(slug):
                    source = ScheduleAssignment.objects.create(
                        schedule_date=self.day, lane=ScheduleAssignment.FLIGHTS,
                        start_time=time(8, 15), end_time=time(10, 15), title=f'Copy {grouped}',
                        group_key=f'auto-paste-{slug}' if grouped else '',
                    )
                    originals = [source]
                    if grouped:
                        originals.append(ScheduleAssignment.objects.create(
                            schedule_date=self.day, lane=ScheduleAssignment.FLIGHTS,
                            start_time=time(9), end_time=time(10, 30), title='Wing',
                            group_key=source.group_key,
                        ))
                    copied = self.copy([source.pk], namespace).json()
                    target = datetime.combine(self.day, time.fromisoformat(copied['time'])) + timedelta(hours=1)
                    response = self.paste(copied['token'], namespace, date=target.date().isoformat(), time=target.strftime('%H:%M'))
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(len(response.json()['items']), len(originals))
                    for original, item in zip(originals, response.json()['items']):
                        clone = ScheduleAssignment.objects.get(pk=item['id'])
                        self.assertEqual(clone.start_time, (datetime.combine(self.day, original.start_time) + timedelta(hours=1)).time())
                        self.assertEqual(clone.end_time, (datetime.combine(self.day, original.end_time) + timedelta(hours=1)).time())
                        original.refresh_from_db()
                    self.assertEqual(source.start_time, time(8, 15))
                    self.assertEqual(source.end_time, time(10, 15))

    def test_overnight_offsets_roll_into_the_correct_destination_date(self):
        self.flight.start_time = time(23)
        self.flight.end_time = time(1)
        self.flight.group_key = 'overnight'
        self.flight.save()
        ScheduleAssignment.objects.create(
            schedule_date=date(2026, 10, 18), lane=ScheduleAssignment.MAINTENANCE,
            start_time=time(1), end_time=time(3), group_key='overnight',
            code=ScheduleCode.objects.create(code='MX', code_type=ScheduleCode.MX),
        )
        response = self.paste(self.copy().json()['token'], time='23:30')
        self.assertEqual(response.status_code, 200)
        flight, mx = [ScheduleAssignment.objects.get(pk=item['id']) for item in response.json()['items']]
        self.assertEqual((flight.schedule_date, flight.start_time, flight.end_time), (date(2026, 10, 18), time(23, 30), time(1, 30)))
        self.assertEqual((mx.schedule_date, mx.start_time, mx.end_time), (date(2026, 10, 19), time(1, 30), time(3, 30)))

    def test_vmfa_121_uses_the_same_controls_and_can_only_copy_its_own_flights(self):
        with unit_scope('vmfa-121'):
            flight = ScheduleAssignment.objects.create(
                schedule_date=self.day, lane=ScheduleAssignment.FLIGHTS,
                start_time=time(9), end_time=time(10), title='121 Flight',
            )
        copied = self.copy([flight.pk], 'vmfa-121')
        self.assertEqual(copied.status_code, 200)
        pasted = self.paste(copied.json()['token'], 'vmfa-121')
        self.assertEqual(pasted.status_code, 200)
        clone = ScheduleAssignment.all_units.get(pk=pasted.json()['items'][0]['id'])
        self.assertEqual(clone.unit, 'vmfa-121')
        self.assertEqual(pasted.json()['url'], '/units/vmfa-121/?week=2026-10-18')
        self.assertEqual(self.copy([self.flight.pk], 'vmfa-121').status_code, 400)
        self.assertEqual(self.paste(copied.json()['token']).status_code, 403)
        for namespace in ('events', 'vmfa-121'):
            page = self.client.get(reverse(f'{namespace}:home'), {'week': self.day.isoformat()})
            self.assertContains(page, 'id="flightCopy"')
            self.assertContains(page, 'id="flightPaste"')
            self.assertContains(page, 'id="flightMultiSelect"')
            self.assertNotContains(page, 'id="flightPasteDialog"')
            self.assertContains(page, 'js/flight-clipboard.js?v=2')

    def test_unauthorized_users_cannot_copy_or_paste_and_do_not_see_controls(self):
        token = self.copy().json()['token']
        user = get_user_model().objects.create_user(username='flight-copy-viewer')
        self.client.force_login(user)
        self.assertEqual(self.copy().status_code, 403)
        self.assertEqual(self.paste(token).status_code, 403)
        page = self.client.get(reverse('events:home'), {'week': self.day.isoformat()})
        self.assertNotContains(page, 'id="flightCopy"')
        UnitAdminAccess.objects.create(user=user, unit='vmfa-121', status=UnitAdminAccess.APPROVED)
        self.assertEqual(self.copy().status_code, 403)
        self.assertEqual(self.paste(token, 'vmfa-121').status_code, 403)
        self.client.logout()
        self.assertEqual(self.copy().status_code, 302)
        self.assertEqual(self.paste(token).status_code, 302)

    def test_clipboard_is_bound_to_user_and_rejects_tampering_expiry_and_invalid_dates(self):
        token = self.copy().json()['token']
        count = ScheduleAssignment.objects.count()
        self.assertEqual(self.paste(token + 'tampered').status_code, 400)
        with patch('django.core.signing.time.time', return_value=0):
            old_token = self.copy().json()['token']
        self.assertEqual(self.paste(old_token).status_code, 400)
        for values in ({'date': 'bad'}, {'date': '2026-02-30'}, {'time': '99:00'}, {'time': ''}):
            self.assertEqual(self.paste(token, **values).status_code, 400)
        self.client.force_login(get_user_model().objects.create_superuser(username='other-copy-admin'))
        self.assertEqual(self.paste(token).status_code, 403)
        self.assertEqual(ScheduleAssignment.objects.count(), count)

    def test_copy_rejects_mixed_nonflight_missing_and_cross_day_selections(self):
        for lane, title in ((ScheduleAssignment.SIMULATOR, 'Simulator'), (ScheduleAssignment.FLIGHTS, 'Notes')):
            item = ScheduleAssignment.objects.create(
                schedule_date=self.day, lane=lane, title=title, start_time=time(9), end_time=time(10),
            )
            self.assertEqual(self.copy([self.flight.pk, item.pk]).status_code, 400)
        self.assertEqual(self.copy([self.flight.pk, 999999]).status_code, 400)
        other_day = ScheduleAssignment.objects.create(
            schedule_date=date(2026, 10, 18), lane=ScheduleAssignment.FLIGHTS,
            start_time=time(9), end_time=time(10),
        )
        self.assertEqual(self.copy([self.flight.pk, other_day.pk]).status_code, 400)
        self.assertEqual(self.client.get(reverse('events:schedule-copy-flights')).status_code, 405)
        self.assertEqual(self.client.get(reverse('events:schedule-paste-flights')).status_code, 405)

    def test_deleted_source_can_be_pasted_but_deleted_roster_references_are_rejected(self):
        token = self.copy().json()['token']
        self.flight.delete()
        self.assertEqual(self.paste(token).status_code, 200)
        Pilot.objects.all().delete()
        self.assertEqual(self.paste(token).status_code, 400)

    def test_failed_group_paste_rolls_back_every_new_node(self):
        other = ScheduleAssignment.objects.create(
            schedule_date=self.day, lane=ScheduleAssignment.FLIGHTS,
            start_time=time(10), end_time=time(11),
        )
        token = self.copy([self.flight.pk, other.pk]).json()['token']
        count = ScheduleAssignment.objects.count()
        real_create = ScheduleAssignment.objects.create
        calls = 0

        def fail_second(**kwargs):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise IntegrityError('Concurrent roster removal')
            return real_create(**kwargs)

        with patch('events.views.ScheduleAssignment.objects.create', side_effect=fail_second):
            self.assertEqual(self.paste(token).status_code, 400)
        self.assertEqual(ScheduleAssignment.objects.count(), count)
