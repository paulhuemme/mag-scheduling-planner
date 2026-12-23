from datetime import date, time

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from .forms import PilotRosterForm
from .models import Personnel, Pilot, PilotQualification, ScheduleAssignment
from .units import unit_scope
from .views import build_schedule_item, build_timeline


class QualificationColorTests(TestCase):
    units = (('vmfa-242', 'events'), ('vmfa-121', 'vmfa-121'))

    def setUp(self):
        self.client.force_login(get_user_model().objects.create_superuser(username='qualification-colors-admin'))

    def test_color_picker_options_and_swatches_in_both_units(self):
        for slug, namespace in self.units:
            with self.subTest(unit=slug), unit_scope(slug):
                url = reverse(f'{namespace}:roster')
                response = self.client.post(url, {
                    'form_type': 'pilot_qualification', 'name': 'Color Qualification', 'color': '#35854a',
                })
                self.assertEqual(response.status_code, 302)
                qualification = PilotQualification.objects.get(name='Color Qualification')
                self.assertEqual(qualification.color, '#35854a')
                response = self.client.get(url, {'section': 'pilots', 'qualification': qualification.pk})
                self.assertContains(response, 'type="color" name="color" value="#35854a"')
                self.assertContains(response, 'id="pilot_qualification_color"')
                self.assertContains(response, f'<option value="{qualification.pk}" data-color="#35854a">')
                self.assertContains(response, 'aria-label="#35854a"')
                self.assertContains(response, 'js/pilot-qualification-colors.js?v=1')

    def test_pilots_inherit_qualification_color_on_create_and_edit(self):
        for slug, namespace in self.units:
            with self.subTest(unit=slug), unit_scope(slug):
                url = reverse(f'{namespace}:roster')
                qualification = PilotQualification.objects.get(key=Pilot.SECTION_LEAD)
                qualification.color = '#35854a'
                qualification.save(update_fields=['color'])
                # The inherited color must also work when a disabled picker is omitted from POST.
                response = self.client.post(url, {
                    'form_type': 'pilot', 'name': 'New Pilot', 'qualification': qualification.pk,
                })
                self.assertEqual(response.status_code, 302)
                pilot = Pilot.objects.get(name='New Pilot')
                self.assertEqual(pilot.color, '#35854a')
                personnel = Personnel.objects.create(name=pilot.name, pilot=pilot, color=pilot.color)
                other_qualification = PilotQualification.objects.get(key=Pilot.WTI)
                other_qualification.color = '#9636ac'
                other_qualification.save(update_fields=['color'])
                response = self.client.post(url, {
                    'form_type': 'pilot', 'pilot_id': pilot.pk, 'name': pilot.name,
                    'qualification': other_qualification.pk, 'color': '#000000',
                })
                self.assertEqual(response.status_code, 302)
                pilot.refresh_from_db()
                personnel.refresh_from_db()
                self.assertEqual(pilot.color, '#9636ac')
                self.assertEqual(personnel.color, '#9636ac')
                assignment = ScheduleAssignment.objects.create(
                    pilot=pilot, lane=ScheduleAssignment.FLIGHTS, schedule_date=date(2026, 10, 17),
                    start_time=time(9), end_time=time(10),
                )
                self.assertEqual(build_schedule_item(assignment, build_timeline())['color'], '#9636ac')

    def test_updating_qualification_recolors_existing_pilots_and_personnel_only_in_that_unit(self):
        saved = {}
        for slug, _ in self.units:
            with unit_scope(slug):
                qualification = PilotQualification.objects.get(key=Pilot.SECTION_LEAD)
                pilot = Pilot.objects.create(name='Existing Pilot', qualification=qualification, color='#123456')
                personnel = Personnel.objects.create(name=pilot.name, pilot=pilot, color=pilot.color)
                unqualified = Pilot.objects.create(name='Unqualified', color='#456789')
                saved[slug] = qualification, pilot, personnel, unqualified
        for slug, namespace in self.units:
            with self.subTest(unit=slug), unit_scope(slug):
                qualification, pilot, personnel, unqualified = saved[slug]
                response = self.client.post(reverse(f'{namespace}:roster'), {
                    'form_type': 'pilot_qualification', 'qualification_id': qualification.pk,
                    'name': qualification.name, 'color': '#54aaff',
                })
                self.assertEqual(response.status_code, 302)
                for obj in (qualification, pilot, personnel):
                    obj.refresh_from_db()
                    self.assertEqual(obj.color, '#54aaff')
                unqualified.refresh_from_db()
                self.assertEqual(unqualified.color, '#456789')
                if slug == 'vmfa-242':
                    saved['vmfa-121'][1].refresh_from_db()
                    self.assertEqual(saved['vmfa-121'][1].color, '#123456')

    def test_invalid_colors_are_rejected_without_recoloring_pilots(self):
        for slug, namespace in self.units:
            with self.subTest(unit=slug), unit_scope(slug):
                qualification = PilotQualification.objects.get(key=Pilot.SECTION_LEAD)
                pilot = Pilot.objects.create(name='Unchanged Pilot', qualification=qualification, color='#123456')
                for color in ('red', '#xyzxyz', '#123', '#1234567'):
                    response = self.client.post(reverse(f'{namespace}:roster'), {
                        'form_type': 'pilot_qualification', 'qualification_id': qualification.pk,
                        'name': qualification.name, 'color': color,
                    })
                    self.assertEqual(response.status_code, 200)
                    self.assertIn('color', response.context['qualification_form'].errors)
                pilot.refresh_from_db()
                qualification.refresh_from_db()
                self.assertEqual(pilot.color, '#123456')
                self.assertEqual(qualification.color, '')

    def test_legacy_qualifications_and_no_qualification_keep_manual_pilot_colors(self):
        qualification = PilotQualification.objects.get(key=Pilot.SECTION_LEAD)
        for value in ('', qualification.pk):
            with self.subTest(qualification=value):
                form = PilotRosterForm({'name': 'Manual Pilot', 'qualification': value, 'color': '#123456'})
                self.assertTrue(form.is_valid(), form.errors)
                self.assertEqual(form.save().color, '#123456')
        qualification.color = '#35854a'
        qualification.save(update_fields=['color'])
        response = self.client.post(reverse('events:roster'), {
            'form_type': 'pilot_qualification', 'qualification_id': qualification.pk, 'name': 'Renamed Qualification',
        })
        self.assertEqual(response.status_code, 302)
        qualification.refresh_from_db()
        self.assertEqual(qualification.color, '#35854a')

    def test_other_units_qualification_colors_cannot_be_assigned_or_updated(self):
        with unit_scope('vmfa-121'):
            qualification = PilotQualification.objects.get(key=Pilot.WTI)
            qualification.color = '#35854a'
            qualification.save(update_fields=['color'])
        url = reverse('events:roster')
        response = self.client.post(url, {
            'form_type': 'pilot', 'name': 'Invalid Pilot', 'qualification': qualification.pk,
        })
        self.assertEqual(response.status_code, 200)
        self.assertIn('qualification', response.context['pilot_form'].errors)
        response = self.client.post(url, {
            'form_type': 'pilot_qualification', 'qualification_id': qualification.pk,
            'name': qualification.name, 'color': '#ffffff',
        })
        self.assertEqual(response.status_code, 404)
        qualification.refresh_from_db()
        self.assertEqual(qualification.color, '#35854a')
