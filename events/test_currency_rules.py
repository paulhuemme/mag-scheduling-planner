from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from .forms import CurrencyRuleForm
from .models import CurrencyRule, ScheduleCode
from .units import unit_scope


class CurrencyRuleCodeChoicesTests(TestCase):
    def setUp(self):
        self.client.force_login(get_user_model().objects.create_superuser(username='currency-choice-admin'))
        ScheduleCode.objects.all().delete()
        self.flight_first = ScheduleCode.objects.create(code='Z-FLIGHT', label='First Flight', code_type=ScheduleCode.EVENT, order=10)
        self.flight_second = ScheduleCode.objects.create(code='B-FLIGHT', label='Second Flight', code_type=ScheduleCode.EVENT, order=20)
        self.sim_first = ScheduleCode.objects.create(code='Z-SIM', label='First Simulator', code_type=ScheduleCode.SIMULATOR, order=0)
        self.sim_second = ScheduleCode.objects.create(code='A-SIM', label='Second Simulator', code_type=ScheduleCode.SIMULATOR, order=10)
        self.excluded = [
            ScheduleCode.objects.create(code=f'EXCLUDED-{kind}', label=kind, code_type=kind)
            for kind in (ScheduleCode.AIRSPACE, ScheduleCode.DUTY, ScheduleCode.SNIV, ScheduleCode.MX,
                         ScheduleCode.S2, ScheduleCode.S4, ScheduleCode.S5, ScheduleCode.S6)
        ]

    def values(self, required_code, **extra):
        return {'event_code': self.flight_first.pk, 'required_code': required_code.pk, 'lookback_days': 30, 'notes': '', **extra}

    def test_required_prior_event_only_lists_flights(self):
        response = self.client.get(reverse('events:currency-rules'))
        self.assertEqual(response.status_code, 200)
        field = response.context['form']['required_code']
        self.assertEqual(list(field.field.queryset), [self.flight_first, self.flight_second])
        html = str(field)
        positions = [html.index(f'value="{code.pk}"') for code in (self.flight_first, self.flight_second)]
        self.assertEqual(positions, sorted(positions))
        for code in [self.sim_first, self.sim_second, *self.excluded]:
            self.assertNotIn(f'value="{code.pk}"', html)

    def test_flight_event_field_remains_flight_only(self):
        self.assertEqual(list(CurrencyRuleForm().fields['event_code'].queryset), [self.flight_first, self.flight_second])

    def test_removed_codes_are_not_available_in_any_currency_form(self):
        from .currency_forms import CodeGroupForm, PolicyForm, RequirementForm, TrainingRecordForm
        self.flight_first.is_active = False
        self.flight_first.save()
        self.sim_first.is_active = False
        self.sim_first.save()
        fields = [CurrencyRuleForm().fields['event_code'], CurrencyRuleForm().fields['required_code'],
                  PolicyForm().fields['target_codes'], RequirementForm().fields['code'],
                  CodeGroupForm().fields['codes'], TrainingRecordForm().fields['codes']]
        for field in fields:
            self.assertNotIn(self.flight_first, field.queryset)
            self.assertNotIn(self.sim_first, field.queryset)

    def test_flight_requirements_can_be_saved(self):
        for required in (self.flight_first, self.flight_second):
            with self.subTest(required=required.code):
                response = self.client.post(reverse('events:currency-rules'), self.values(required))
                self.assertEqual(response.status_code, 302)
                self.assertTrue(CurrencyRule.objects.filter(event_code=self.flight_first, required_code=required).exists())

    def test_other_code_types_are_rejected_when_posted(self):
        for code in [self.sim_first, self.sim_second, *self.excluded]:
            for field in ('event_code', 'required_code'):
                with self.subTest(kind=code.code_type, field=field):
                    response = self.client.post(reverse('events:currency-rules'), {
                        **self.values(self.flight_second), field: code.pk,
                    })
                    self.assertEqual(response.status_code, 200)
                    self.assertIn(field, response.context['form'].errors)
        self.assertFalse(CurrencyRule.objects.exists())

    def test_existing_simulator_requirement_can_be_replaced_with_a_flight(self):
        rule = CurrencyRule.objects.create(event_code=self.flight_first, required_code=self.sim_first)
        page = self.client.get(reverse('events:currency-rules'), {'rule': rule.pk})
        self.assertEqual(page.context['form']['required_code'].value(), self.sim_first.pk)
        response = self.client.post(reverse('events:currency-rules'), self.values(
            self.flight_second, rule_id=rule.pk, lookback_days=45, notes='Updated rule',
        ))
        self.assertEqual(response.status_code, 302)
        rule.refresh_from_db()
        self.assertEqual(rule.required_code_id, self.flight_second.pk)
        self.assertEqual(rule.lookback_days, 45)
        self.assertEqual(rule.notes, 'Updated rule')

    def test_existing_legacy_rules_are_not_modified_by_changing_choices(self):
        for required in (self.sim_first, self.excluded[0]):
            with self.subTest(required=required.code):
                rule = CurrencyRule.objects.create(event_code=self.flight_first, required_code=required)
                original = CurrencyRule.objects.filter(pk=rule.pk).values().get()
                self.client.get(reverse('events:currency-rules'), {'rule': rule.pk})
                response = self.client.post(reverse('events:currency-rules'), self.values(required, rule_id=rule.pk))
                self.assertEqual(response.status_code, 200)
                self.assertEqual(CurrencyRule.objects.filter(pk=rule.pk).values().get(), original)

    def test_choices_and_validation_stay_with_the_selected_unit(self):
        with unit_scope('vmfa-121'):
            ScheduleCode.objects.all().delete()
            flight = ScheduleCode.objects.create(code='121-FLIGHT', label='121 Flight', code_type=ScheduleCode.EVENT, order=10)
            simulator = ScheduleCode.objects.create(code='121-SIM', label='121 Simulator', code_type=ScheduleCode.SIMULATOR, order=0)
            ScheduleCode.objects.create(code='121-DUTY', label='121 Duty', code_type=ScheduleCode.DUTY)
        url = reverse('vmfa-121:currency-rules')
        response = self.client.get(url)
        with unit_scope('vmfa-121'):
            for field in ('event_code', 'required_code'):
                self.assertEqual(list(response.context['form'].fields[field].queryset), [flight])
        response = self.client.post(url, {'event_code': flight.pk, 'required_code': self.sim_first.pk, 'lookback_days': 30})
        self.assertEqual(response.status_code, 200)
        self.assertIn('required_code', response.context['form'].errors)
        response = self.client.post(url, {'event_code': flight.pk, 'required_code': simulator.pk, 'lookback_days': 30})
        self.assertEqual(response.status_code, 200)
        self.assertIn('required_code', response.context['form'].errors)
        response = self.client.post(url, {'event_code': flight.pk, 'required_code': flight.pk, 'lookback_days': 30})
        self.assertEqual(response.status_code, 302)
        self.assertTrue(CurrencyRule.all_units.filter(unit='vmfa-121', event_code=flight, required_code=flight).exists())

    def test_dropdown_labels_are_only_the_code_in_both_units(self):
        for slug, namespace in (('vmfa-242', 'events'), ('vmfa-121', 'vmfa-121')):
            with self.subTest(unit=slug):
                with unit_scope(slug):
                    flight = ScheduleCode.objects.create(
                        code='FLIGHT-100', label='T&R: 100 | Qual: Section Lead | Envir: Night',
                        code_type=ScheduleCode.EVENT, stage='Stage', tmr='TMR details',
                        environment='Night', notes='Additional details',
                    )
                response = self.client.get(reverse(f'{namespace}:currency-rules'))
                with unit_scope(slug):
                    for name in ('event_code', 'required_code'):
                        bound_field = response.context['form'][name]
                        labels = {str(value): label for value, label in bound_field.field.choices}
                        self.assertEqual(labels[str(flight.pk)], 'FLIGHT-100')
                        self.assertIn(f'<option value="{flight.pk}">FLIGHT-100</option>', str(bound_field))
                        for detail in ('T&amp;R:', 'Qual:', 'Envir:', 'TMR details', 'Additional details'):
                            self.assertNotIn(detail, str(bound_field))
