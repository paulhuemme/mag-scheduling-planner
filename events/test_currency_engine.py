from datetime import date, datetime, time, timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import AccountProfile
from .currency import (annual_due, annual_status, assignment_environment, build_currency_assessment, code_groups,
                       completed_history, install_standard_policies, total_hours)
from .currency_forms import TrainingRecordForm
from .models import (CurrencyCodeGroup, CurrencyPolicy, CurrencyPolicyRequirement, CurrencyRule, Pilot, PilotCurrencyProfile,
                     PilotTrainingRecord, ScheduleAssignment, ScheduleCode, WorkingFlightScheduleCell)
from .units import unit_scope
from .views import build_crew_day_rest_check


class CurrencyEngineTests(TestCase):
    def setUp(self):
        self.day = timezone.localdate() - timedelta(days=1)
        self.pilot = Pilot.objects.create(name='Robo')
        self.code = ScheduleCode.objects.create(code='2103', code_type='event', environment='Day')
        self.profile = PilotCurrencyProfile.objects.create(pilot=self.pilot, flight_hours=750, hours_as_of=self.day - timedelta(days=1),
            instrument_completed=self.day - timedelta(days=100), natops_completed=self.day - timedelta(days=100))
        self.flight = ScheduleAssignment.objects.create(schedule_date=self.day, lane='flights', pilot=self.pilot, code=self.code,
            start_time=time(12), end_time=time(13))
        CurrencyPolicy.objects.update(is_active=False)

    def enable(self, *keys):
        CurrencyPolicy.objects.filter(key__in=keys).update(is_active=True)

    def record(self, days, activity='flight', environment='day', **extra):
        return PilotTrainingRecord.objects.create(pilot=self.pilot, activity=activity, environment=environment, duration_minutes=60,
            completed_at=timezone.make_aware(datetime.combine(self.day - timedelta(days=days), time(10))), **extra)

    def messages(self):
        return [item['message'] for item in build_currency_assessment(self.day)['violations'] if item.get('pilot') == self.pilot.name]

    def map_codes(self, group, *codes):
        CurrencyCodeGroup.objects.get(key=group).codes.set(codes)

    def test_inactivity_band_boundaries_and_all_requirements(self):
        self.enable('inactive-16-30', 'inactive-31-60', 'inactive-61-90', 'inactive-91-365')
        for days, title, count in [(15, None, 0), (16, '16–30', 1), (30, '16–30', 1), (31, '31–60', 3),
                                   (60, '31–60', 3), (61, '61–90', 3), (90, '61–90', 3), (91, '91–365', 1), (365, '91–365', 1)]:
            with self.subTest(days=days):
                PilotTrainingRecord.objects.all().delete()
                self.record(days)
                messages = self.messages()
                self.assertEqual(len(messages), count)
                if title:
                    self.assertTrue(all(title in message for message in messages))

    def test_unfinished_return_requirements_persist_after_first_day_flight(self):
        self.enable('inactive-31-60')
        self.record(40)
        self.record(1)
        messages = self.messages()
        self.assertEqual(len(messages), 2)
        self.assertTrue(any('EP Exam' in item for item in messages))
        self.assertTrue(any('EP Sim' in item for item in messages))
        self.record(2, activity='ep_exam', environment='')
        self.record(2, activity='ep_sim', environment='')
        self.assertEqual(self.messages(), [])

    def test_night_return_does_not_satisfy_day_flight(self):
        self.enable('inactive-16-30')
        self.record(20)
        self.record(1, environment='night')
        self.assertIn('day Flight', self.messages()[0])

    def test_completed_natops_baseline_can_satisfy_return_prerequisite(self):
        self.enable('inactive-61-90')
        self.record(70)
        self.record(2)
        self.record(1, activity='ep_exam', environment='')
        self.profile.natops_completed = self.day - timedelta(days=3)
        self.profile.save()
        self.assertEqual(self.messages(), [])

    def test_bfm_exactly_750_uses_six_and_fourteen_day_counts(self):
        self.enable('bfm-750-or-less', 'bfm-over-750')
        self.map_codes('bfm', self.code)
        self.record(7)
        self.record(12)
        messages = self.messages()
        self.assertEqual(len(messages), 1)
        self.assertIn('within 6 days', messages[0])
        self.profile.flight_hours = Decimal('750.1')
        self.profile.save()
        self.assertEqual(self.messages(), [])
        PilotTrainingRecord.objects.all().delete()
        self.record(14)
        self.record(30)
        self.assertEqual(self.messages(), [])
        PilotTrainingRecord.objects.all().delete()
        self.record(15)
        self.record(30)
        self.assertIn('within 14 days', self.messages()[0])

    def test_bfm_windows_are_inclusive_and_each_flight_counts_once(self):
        self.enable('bfm-750-or-less')
        self.map_codes('bfm', self.code)
        self.record(6)
        self.record(14)
        self.assertEqual(self.messages(), [])
        PilotTrainingRecord.objects.all().delete()
        record = self.record(5)
        record.codes.add(self.code, ScheduleCode.objects.create(code='2201', code_type='event'))
        self.assertIn('needs 2 Flight', self.messages()[0])

    def test_bfm_missing_hours_is_reported_and_hours_increment_after_baseline(self):
        self.enable('bfm-750-or-less', 'bfm-over-750')
        self.map_codes('bfm', self.code)
        self.record(1)
        self.profile.flight_hours = None
        self.profile.save()
        self.assertIn('Enter total flight hours', self.messages()[0])
        self.profile.flight_hours = Decimal('749.5')
        self.profile.hours_as_of = self.day - timedelta(days=2)
        self.profile.save()
        histories = completed_history([self.pilot.pk], datetime.combine(self.day, time(12)), code_groups())
        self.assertEqual(total_hours(self.profile, histories[self.pilot.pk], datetime.combine(self.day, time(12))), Decimal('750.5'))

    def test_strafe_and_night_strafe_requirements(self):
        self.enable('day-strafe', 'night-strafe', 'night-flight')
        self.map_codes('strafe', self.code)
        self.record(31)
        self.assertTrue(any('Day strafe' in message for message in self.messages()))
        self.record(30)
        self.assertEqual(self.messages(), [])
        self.code.environment = 'Night'
        self.code.save()
        self.record(10)
        self.assertTrue(any('2203' in message for message in self.messages()))
        record = self.record(30)
        record.codes.add(ScheduleCode.objects.create(code='2203', code_type='event'))
        self.assertEqual(self.messages(), [])

    def test_night_vl_requires_day_vl_and_night_requires_recent_flight(self):
        self.enable('night-vl', 'night-flight')
        self.map_codes('vl', self.code)
        self.code.environment = 'Night'
        self.code.save()
        self.record(16, activity='vl', environment='night')
        self.assertEqual(len(self.messages()), 2)
        self.record(15)
        self.assertEqual(len(self.messages()), 1)
        self.record(30, activity='vl', environment='day')
        self.assertEqual(self.messages(), [])

    def test_schedule_only_counts_completed_flights_and_manual_links_are_not_duplicated(self):
        prior = ScheduleAssignment.objects.create(schedule_date=self.day - timedelta(days=1), lane='flights', pilot=self.pilot,
            code=self.code, start_time=time(10), end_time=time(11))
        before = datetime.combine(self.day, time(12))
        self.assertEqual(completed_history([self.pilot.pk], before, code_groups())[self.pilot.pk], [])
        cell = WorkingFlightScheduleCell.objects.create(schedule_date=prior.schedule_date, section='flights', row_key=f'flight-{prior.pk}',
            field_name='completed', value='yes')
        self.assertEqual(len(completed_history([self.pilot.pk], before, code_groups())[self.pilot.pk]), 1)
        self.record(1, assignment=prior)
        self.assertEqual(len(completed_history([self.pilot.pk], before, code_groups())[self.pilot.pk]), 1)
        cell.value = 'no'
        cell.save()
        PilotTrainingRecord.objects.all().delete()
        self.assertEqual(completed_history([self.pilot.pk], before, code_groups())[self.pilot.pk], [])

    def test_simulator_code_mapping_and_additional_flight_codes_work(self):
        self.enable('inactive-31-60')
        self.record(40)
        self.record(1)
        self.record(2, activity='ep_exam', environment='')
        sim_code = ScheduleCode.objects.create(code='EP-X', code_type='simulator')
        self.map_codes('ep_sim', sim_code)
        sim = self.record(2, activity='simulator', environment='')
        sim.codes.add(sim_code)
        self.assertEqual(self.messages(), [])
        extra = ScheduleCode.objects.create(code='9999', code_type='event')
        self.flight.additional_codes.add(extra)
        CurrencyRule.objects.create(event_code=extra, required_code=self.code, lookback_days=3)
        self.assertTrue(any('9999' in message for message in self.messages()))
        self.record(1).codes.add(self.code)
        self.assertEqual(self.messages(), [])

    def test_annual_checks_due_this_month_or_overdue_but_not_next_month(self):
        month_start = self.day.replace(day=1)
        due_this_month = month_start + timedelta(days=27)
        self.profile.instrument_completed = due_this_month.replace(year=due_this_month.year - 1)
        next_month = (month_start + timedelta(days=32)).replace(day=1)
        self.profile.natops_completed = next_month.replace(year=next_month.year - 1)
        statuses = annual_status(self.pilot, self.profile, [], self.day)
        self.assertEqual([item['flag'] for item in statuses], [True, False])
        self.profile.natops_completed = self.day - timedelta(days=800)
        self.assertTrue(annual_status(self.pilot, self.profile, [], self.day)[1]['flag'])
        self.assertEqual(annual_due(date(2024, 2, 29)), date(2025, 2, 28))

    def test_annual_completed_ledger_renews_check_and_no_history_cannot_pass(self):
        self.profile.natops_completed = self.day - timedelta(days=800)
        self.profile.save()
        self.record(1, activity='natops', environment='')
        self.assertFalse(any('NATOPS check overdue' in message for message in self.messages()))
        self.assertTrue(any('No completed flight history' in message for message in self.messages()))

    def test_unknown_environment_and_missing_mappings_are_visible(self):
        self.enable('bfm-750-or-less')
        self.code.environment = ''
        self.code.save()
        self.assertEqual(assignment_environment(self.flight), '')
        result = build_currency_assessment(self.day)
        self.assertFalse(result['ok'])
        self.assertTrue(any(item['type'] == 'Configuration' for item in result['violations']))
        self.assertTrue(any('Day/night is unknown' in item['message'] for item in result['violations']))

    def test_installation_preserves_edits_and_unit_data_is_isolated(self):
        own = CurrencyPolicy.objects.get(key='night-flight')
        own.title = 'Edited by admin'
        own.save()
        install_standard_policies()
        own.refresh_from_db()
        self.assertEqual(own.title, 'Edited by admin')
        with unit_scope('vmfa-121'):
            self.assertEqual(CurrencyPolicy.objects.count(), 10)
            self.assertEqual(PilotTrainingRecord.objects.count(), 0)
            self.assertNotIn('Edited by admin', list(CurrencyPolicy.objects.values_list('title', flat=True)))


class CrewLimitsTests(TestCase):
    def setUp(self):
        self.day = timezone.localdate() - timedelta(days=1)
        self.pilot = Pilot.objects.create(name='Gump')
        self.day_code = ScheduleCode.objects.create(code='DAY', environment='day', brief_hours=1)
        self.night_code = ScheduleCode.objects.create(code='NIGHT', environment='night', brief_hours=1)

    def flight(self, start, end, code=None, day=None, **extra):
        return ScheduleAssignment.objects.create(schedule_date=day or self.day, lane='flights', pilot=self.pilot,
            code=code or self.day_code, start_time=start, end_time=end, **extra)

    def violations(self, kind):
        return [item for item in build_crew_day_rest_check(self.day)['violations'] if item['type'] == kind]

    def test_day_limit_starts_at_brief_and_ends_at_landing(self):
        self.flight(time(7), time(8))
        last = self.flight(time(17), time(18))
        self.assertEqual(self.violations('Crew Day'), [])
        last.end_time = time(18, 1)
        last.save()
        self.assertEqual(len(self.violations('Crew Day')), 1)

    def test_night_limit_exactly_ten_hours_and_overnight(self):
        self.flight(time(7), time(8))
        last = self.flight(time(15), time(16), code=self.night_code)
        self.assertEqual(self.violations('Crew Day'), [])
        last.end_time = time(16, 1)
        last.save()
        self.assertEqual(len(self.violations('Crew Day')), 1)
        ScheduleAssignment.objects.all().delete()
        self.flight(time(22), time(1), code=self.night_code)
        self.assertEqual(self.violations('Crew Day'), [])

    def test_simulator_only_has_no_flight_crew_day_limit(self):
        code = ScheduleCode.objects.create(code='SIM', code_type='simulator')
        ScheduleAssignment.objects.create(schedule_date=self.day, lane='simulator', pilot=self.pilot, code=code, start_time=time(5), end_time=time(22))
        self.assertEqual(self.violations('Crew Day'), [])

    def test_rest_uses_latest_prior_event_end_and_next_brief_ten_hours(self):
        previous = self.day - timedelta(days=1)
        self.flight(time(20), time(23), day=previous, code=self.night_code)
        self.flight(time(21), time(22), day=previous, code=self.night_code)
        flight = self.flight(time(10), time(11))
        self.assertEqual(self.violations('Crew Rest'), [])
        flight.start_time = time(9, 59)
        flight.save()
        self.assertEqual(len(self.violations('Crew Rest')), 1)


class CurrencyToolsFormTests(TestCase):
    def setUp(self):
        self.admin = get_user_model().objects.create_superuser(username='currency-tools-admin')
        self.client.force_login(self.admin)
        self.pilot = Pilot.objects.create(name='Sicario')

    def policy_values(self):
        return {'title': 'Future code policy', 'target': 'flight', 'is_active': 'on', 'requirements-TOTAL_FORMS': 2,
                'requirements-INITIAL_FORMS': 0, 'requirements-MIN_NUM_FORMS': 1, 'requirements-MAX_NUM_FORMS': 20,
                'requirements-0-activity': 'flight', 'requirements-0-code_text': 'FUTURE1', 'requirements-0-count': 1, 'requirements-0-lookback_days': 6,
                'requirements-1-activity': 'ep_sim', 'requirements-1-code_text': 'FUTURE2', 'requirements-1-count': 2, 'requirements-1-lookback_days': 14}

    def test_rules_can_be_created_without_codes_and_multiple_requirements_survive(self):
        response = self.client.post(reverse('events:currency-policies'), self.policy_values())
        self.assertEqual(response.status_code, 302)
        policy = CurrencyPolicy.objects.get(title='Future code policy')
        self.assertEqual(list(policy.requirements.values_list('code_text', flat=True)), ['FUTURE1', 'FUTURE2'])
        self.assertContains(self.client.get(reverse('events:currency-rules')), 'Future code policy')
        page = self.client.get(reverse('events:currency-policies'), {'policy': policy.pk})
        self.assertContains(page, 'Add Requirement')

    def test_bad_windows_ranges_and_counts_are_rejected_without_partial_save(self):
        values = self.policy_values()
        values.update({'min_inactive_days': 60, 'max_inactive_days': 30, 'requirements-0-count': 0})
        self.assertEqual(self.client.post(reverse('events:currency-policies'), values).status_code, 200)
        self.assertFalse(CurrencyPolicy.objects.filter(title='Future code policy').exists())
        values = self.policy_values()
        values['requirements-0-lookback_days'] = ''
        self.assertEqual(self.client.post(reverse('events:currency-policies'), values).status_code, 200)
        self.assertFalse(CurrencyPolicy.objects.filter(title='Future code policy').exists())

    def test_group_form_supports_new_codes_and_rejects_foreign_unit_codes(self):
        code = ScheduleCode.objects.create(code='ANY-FUTURE', code_type='event')
        response = self.client.post(reverse('events:currency-code-groups'), {'key': 'bfm', 'codes': [code.pk]})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(list(CurrencyCodeGroup.objects.get(key='bfm').codes.all()), [code])
        with unit_scope('vmfa-121'):
            foreign = ScheduleCode.objects.create(code='FOREIGN', code_type='event')
        response = self.client.post(reverse('events:currency-code-groups'), {'key': 'bfm', 'codes': [foreign.pk]})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(list(CurrencyCodeGroup.objects.get(key='bfm').codes.all()), [code])

    def test_profile_dates_and_manual_records_can_be_managed(self):
        url = reverse('events:pilot-currency')
        yesterday = timezone.localdate() - timedelta(days=1)
        response = self.client.post(url, {'action': 'profile', 'pilot': self.pilot.pk, 'profile-flight_hours': 750,
            'profile-hours_as_of': yesterday.isoformat(), 'profile-instrument_completed': yesterday.isoformat(), 'profile-natops_completed': yesterday.isoformat()})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(PilotCurrencyProfile.objects.get(pilot=self.pilot).flight_hours, Decimal('750'))
        response = self.client.post(url, {'action': 'record', 'pilot': self.pilot.pk, 'activity': 'ep_exam',
            'completed_at': f'{yesterday}T09:00', 'duration_minutes': 0})
        self.assertEqual(response.status_code, 302)
        record = PilotTrainingRecord.objects.get(pilot=self.pilot)
        self.assertEqual(record.created_by, self.admin)
        self.assertContains(self.client.get(url, {'pilot': self.pilot.pk}), 'EP Exam')
        self.assertEqual(self.client.post(url, {'action': 'delete_record', 'pilot': self.pilot.pk, 'record_id': record.pk}).status_code, 302)
        self.assertFalse(PilotTrainingRecord.objects.exists())

    def test_ledger_rejects_future_completions_wrong_pilot_nodes_and_missing_day_night(self):
        tomorrow = timezone.localdate() + timedelta(days=1)
        form = TrainingRecordForm({'pilot': self.pilot.pk, 'activity': 'flight', 'completed_at': f'{tomorrow}T09:00', 'duration_minutes': 60})
        self.assertFalse(form.is_valid())
        self.assertIn('completed_at', form.errors)
        self.assertIn('environment', form.errors)

    def test_access_unit_scoping_and_csrf(self):
        policy = CurrencyPolicy.objects.first()
        self.assertEqual(self.client.get(reverse('vmfa-121:currency-policies'), {'policy': policy.pk}).status_code, 404)
        for namespace in ('events', 'vmfa-121'):
            self.assertEqual(self.client.get(reverse(f'{namespace}:pilot-currency')).status_code, 200)
            self.assertEqual(self.client.get(reverse(f'{namespace}:currency-code-groups')).status_code, 200)
        viewer = get_user_model().objects.create_user(username='currency-tools-viewer')
        self.client.force_login(viewer)
        self.assertEqual(self.client.get(reverse('events:pilot-currency')).status_code, 200)
        self.assertEqual(self.client.post(reverse('events:pilot-currency'), {}).status_code, 403)
        self.assertEqual(self.client.post(reverse('events:currency-policies'), self.policy_values()).status_code, 403)
        self.assertEqual(self.client.post(reverse('events:currency-code-groups'), {'key': 'bfm'}).status_code, 403)
        protected = Client(enforce_csrf_checks=True)
        protected.force_login(self.admin)
        self.assertEqual(protected.post(reverse('events:currency-policies'), self.policy_values()).status_code, 403)
        AccountProfile.objects.create(user=viewer, access_status='pending')
        self.client.force_login(viewer)
        self.assertEqual(self.client.get(reverse('events:pilot-currency')).status_code, 302)
