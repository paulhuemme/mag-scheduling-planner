from datetime import date, time

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from .forms import MonthlyFlightFlowForm, MonthlyFlowPresetForm
from .models import MonthlyFlightFlow, MonthlyFlowPreset
from .views import serialize_monthly_flow


class MonthlyFlowNameTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username='monthly-flow-name-test', password='test', is_staff=True, is_superuser=True,
        )
        self.client.force_login(self.user)

    def test_new_flow_forms_require_a_node_name(self):
        preset_form = MonthlyFlowPresetForm(locked_node_type=MonthlyFlowPreset.FLIGHT_WINDOW)
        flow_form = MonthlyFlightFlowForm(
            month_start=date(2026, 9, 1), locked_node_type=MonthlyFlightFlow.FLIGHT_WINDOW,
        )
        self.assertEqual(preset_form['title'].value(), '')
        self.assertEqual(flow_form['title'].value(), '')
        self.assertTrue(preset_form.fields['title'].required)
        self.assertTrue(flow_form.fields['title'].required)

    def test_editor_copy_is_removed_and_preset_name_is_shown(self):
        MonthlyFlowPreset.objects.create(title='Evening Push', start_time=time(18))
        response = self.client.get(reverse('events:month-nodes'), {'type': 'flight_window'})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Evening Push')
        self.assertNotContains(response, 'Node Editor')
        self.assertNotContains(response, 'Drag Options')
        self.assertNotContains(response, 'Create reusable flows')

    def test_dropped_flow_shows_wave_plan_but_keeps_preset_node_name_for_editing(self):
        preset = MonthlyFlowPreset.objects.create(title='Evening Push', start_time=time(18))
        response = self.client.post(reverse('events:month-drop-node'), {
            'node_type': 'flight_window',
            'preset_id': preset.id,
            'flow_date': '2026-09-19',
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['flow']['display_label'], '4 pit 4 pit 4')
        self.assertEqual(response.json()['flow']['title'], 'Evening Push')
        self.assertEqual(MonthlyFlightFlow.objects.get().title, 'Evening Push')

    def test_monthly_calendar_uses_custom_wave_plan_as_flow_label(self):
        flow = MonthlyFlightFlow.objects.create(
            month=date(2026, 9, 1), flow_date=date(2026, 9, 19),
            title='Evening Push', start_time=time(18), wave_plan='2 pit 2',
        )
        response = self.client.get(reverse('events:month'), {'month': '2026-09'})
        day = next(day for week in response.context['calendar_weeks'] for day in week if day['date'] == flow.flow_date)
        self.assertEqual(day['flows'][0]['display_label'], '2 pit 2')
        self.assertEqual(day['flows'][0]['title'], 'Evening Push')
        self.assertContains(response, 'data-display-label="2 pit 2"')

    def test_old_default_title_does_not_appear_as_node_label(self):
        preset = MonthlyFlowPreset.objects.create(title='Flight Window', start_time=time(8))
        flow = MonthlyFlightFlow.objects.create(
            month=date(2026, 9, 1), flow_date=date(2026, 9, 19),
            title='Flight Window', start_time=time(8),
        )
        self.assertEqual(preset.display_name, 'Flow')
        self.assertEqual(flow.display_name, 'Flow')
        self.assertEqual(serialize_monthly_flow(flow)['display_label'], '4 pit 4 pit 4')
        self.assertEqual(serialize_monthly_flow(flow)['title'], 'Flow')

    def test_exercise_calendar_uses_compact_copy_and_one_date_range(self):
        flow = MonthlyFlightFlow.objects.create(
            month=date(2026, 9, 1), flow_date=date(2026, 9, 14),
            node_type=MonthlyFlightFlow.EXERCISE, title='Northern Drill',
            start_time=time(0), recurrence_start_date=date(2026, 9, 14),
            recurrence_end_date=date(2026, 9, 18), notes='Night operations',
        )
        response = self.client.get(reverse('events:month-flows'), {
            'month': '2026-09', 'type': 'exercise',
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['form']['title'].value(), '')
        self.assertEqual(response.context['form'].fields['title'].label, 'Exercise Title')
        self.assertNotContains(response, 'Edit exercise calendar for September 2026')
        self.assertNotContains(response, 'Planned Windows')
        self.assertContains(response, 'Northern Drill')
        self.assertContains(response, 'Night operations')
        self.assertContains(response, 'Sep 14, 2026 - Sep 18, 2026', count=1)
        self.assertContains(response, f'flow={flow.pk}')
        self.assertContains(response, 'events-exercise-edit')
