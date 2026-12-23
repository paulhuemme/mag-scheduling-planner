from datetime import date, time

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from accounts.models import UnitAdminAccess
from .forms import ScheduleCodeRosterForm
from .models import ScheduleAssignment, ScheduleCode
from .units import unit_scope


class MxCodeDurationTests(TestCase):
    def setUp(self):
        self.admin = get_user_model().objects.create_superuser(username='mx-duration-admin')
        self.client.force_login(self.admin)
        self.day = date(2026, 10, 17)

    def values(self, hours='1', minutes='0', **extra):
        return {
            'form_type': 'code', 'section': 'mx', 'code_type': ScheduleCode.MX,
            'label': 'Post Flight MX', 'notes': 'Inspection', 'color': '#f0c04c',
            'duration_hours': hours, 'duration_minutes': minutes, **extra,
        }

    def test_one_and_two_hour_nodes_save_and_drop_in_both_units(self):
        for slug, namespace in (('vmfa-242', 'events'), ('vmfa-121', 'vmfa-121')):
            for hours in ('1', '2'):
                with self.subTest(unit=slug, hours=hours):
                    response = self.client.post(reverse(f'{namespace}:roster'), self.values(hours, label=f'{hours} Hour MX'))
                    self.assertEqual(response.status_code, 302)
                    with unit_scope(slug):
                        code = ScheduleCode.objects.get(label=f'{hours} Hour MX')
                        self.assertEqual(code.default_duration_minutes, int(hours) * 60)
                    page = self.client.get(reverse(f'{namespace}:roster'), {'section': 'mx'})
                    self.assertContains(page, 'name="duration_hours"')
                    self.assertContains(page, 'name="duration_minutes"')
                    self.assertContains(page, f'{int(hours) * 60} min')
                    response = self.client.post(reverse(f'{namespace}:schedule-drop'), {
                        'node_type': 'code', 'node_id': code.pk, 'lane': ScheduleAssignment.MAINTENANCE,
                        'date': self.day.isoformat(), 'time': '08:00',
                    })
                    self.assertEqual(response.status_code, 200)
                    node = ScheduleAssignment.all_units.get(pk=response.json()['assignment_id'])
                    self.assertEqual((node.start_time, node.end_time), (time(8), time(8 + int(hours))))
                    self.assertEqual(node.unit, slug)

    def test_duration_edit_loads_saved_hours_and_minutes_without_resizing_existing_nodes(self):
        code = ScheduleCode.objects.create(code='MX', label='MX', code_type=ScheduleCode.MX, default_duration_minutes=90)
        node = ScheduleAssignment.objects.create(
            schedule_date=self.day, lane=ScheduleAssignment.MAINTENANCE,
            start_time=time(8), end_time=time(9, 30), code=code,
        )
        form = ScheduleCodeRosterForm(instance=code, fixed_code_type=ScheduleCode.MX)
        self.assertEqual(form['duration_hours'].value(), '1')
        self.assertEqual(form['duration_minutes'].value(), '30')
        response = self.client.post(reverse('events:roster'), self.values('2', '15', code_id=code.pk))
        self.assertEqual(response.status_code, 302)
        code.refresh_from_db()
        self.assertEqual(code.default_duration_minutes, 135)
        node.refresh_from_db()
        self.assertEqual((node.start_time, node.end_time), (time(8), time(9, 30)))
        page = self.client.get(reverse('events:roster'), {'section': 'mx', 'code': code.pk})
        self.assertEqual(page.context['code_form']['duration_hours'].value(), '2')
        self.assertEqual(page.context['code_form']['duration_minutes'].value(), '15')

    def test_mx_attached_after_a_flight_uses_the_saved_duration(self):
        code = ScheduleCode.objects.create(code='MX', label='MX', code_type=ScheduleCode.MX, default_duration_minutes=120)
        flight = ScheduleAssignment.objects.create(
            schedule_date=self.day, lane=ScheduleAssignment.FLIGHTS, title='Flight',
            start_time=time(8), end_time=time(10),
        )
        response = self.client.post(reverse('events:schedule-connect'), {
            'assignment_id': flight.pk, 'node_type': 'code', 'node_id': code.pk,
        })
        self.assertEqual(response.status_code, 200)
        mx = ScheduleAssignment.objects.get(code=code)
        self.assertEqual((mx.start_time, mx.end_time), (time(10), time(12)))
        self.assertEqual(mx.lane, ScheduleAssignment.MAINTENANCE)

    def test_invalid_or_zero_durations_do_not_save(self):
        for hours, minutes in (('0', '0'), ('-1', '0'), ('2', '7'), ('13', '0'), ('invalid', '0')):
            with self.subTest(hours=hours, minutes=minutes):
                response = self.client.post(reverse('events:roster'), self.values(hours, minutes))
                self.assertEqual(response.status_code, 200)
                self.assertTrue(response.context['code_form'].errors)
        self.assertFalse(ScheduleCode.objects.filter(code_type=ScheduleCode.MX).exists())

    def test_other_node_forms_keep_their_existing_duration_behavior(self):
        for code_type in (ScheduleCode.SNIV, ScheduleCode.S2, ScheduleCode.S4, ScheduleCode.S5, ScheduleCode.S6):
            with self.subTest(code_type=code_type):
                code = ScheduleCode.objects.create(code=code_type.upper(), label=code_type, code_type=code_type, default_duration_minutes=90)
                form = ScheduleCodeRosterForm(instance=code, fixed_code_type=code_type)
                self.assertNotIn('duration_hours', form.fields)
                self.assertNotIn('duration_minutes', form.fields)

    def test_only_approved_admins_for_the_unit_can_save_mx_duration(self):
        user = get_user_model().objects.create_user(username='mx-duration-viewer')
        self.client.force_login(user)
        self.assertEqual(self.client.post(reverse('events:roster'), self.values('2')).status_code, 403)
        UnitAdminAccess.objects.create(user=user, unit='vmfa-121', status=UnitAdminAccess.APPROVED)
        self.assertEqual(self.client.post(reverse('events:roster'), self.values('2')).status_code, 403)
        self.assertEqual(self.client.post(reverse('vmfa-121:roster'), self.values('2')).status_code, 302)
        with unit_scope('vmfa-121'):
            self.assertEqual(ScheduleCode.objects.get(label='Post Flight MX').default_duration_minutes, 120)
