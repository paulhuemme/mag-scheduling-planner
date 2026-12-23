from datetime import date, time

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from .models import MonthlyFlightFlow


class MonthlyFragTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username='monthly-frag-test', password='test', is_staff=True, is_superuser=True,
        )
        self.client.force_login(self.user)

    def frag_data(self, **changes):
        data = {
            'flow_date': '2026-09-21',
            'title': 'Night logistics',
            'start_time': '19:30',
            'poc_name': 'Alex Rivera',
            'poc_phone': '555-0123',
            'poc_email': 'alex@example.com',
        }
        data.update(changes)
        return data

    def test_frag_form_only_requests_date_and_requested_details(self):
        response = self.client.get(reverse('events:month-flows'), {'month': '2026-09', 'type': 'frag'})
        self.assertEqual(response.status_code, 200)
        form = response.context['form']
        self.assertEqual(list(form.fields), [
            'flow_date', 'node_type', 'title', 'start_time',
            'poc_name', 'poc_phone', 'poc_email',
        ])
        self.assertEqual(form['title'].value(), '')
        self.assertEqual(form.fields['start_time'].label, 'Time')
        self.assertContains(response, 'Frags')
        self.assertNotContains(response, 'Planned Windows')

    def test_create_frag_shows_it_on_month_and_preserves_contact_details(self):
        response = self.client.post(
            f'{reverse("events:month-flows")}?month=2026-09&type=frag',
            self.frag_data(),
        )
        self.assertEqual(response.status_code, 302)
        frag = MonthlyFlightFlow.objects.get(node_type=MonthlyFlightFlow.FRAG)
        self.assertEqual(frag.flow_date, date(2026, 9, 21))
        self.assertEqual(frag.start_time, time(19, 30))
        self.assertEqual((frag.poc_name, frag.poc_phone, frag.poc_email), (
            'Alex Rivera', '555-0123', 'alex@example.com',
        ))

        month = self.client.get(reverse('events:month'), {'month': '2026-09'})
        day = next(day for week in month.context['calendar_weeks'] for day in week if day['date'] == frag.flow_date)
        self.assertEqual(day['flows'][0]['title'], 'Night logistics')
        self.assertEqual(day['flows'][0]['poc_name'], 'Alex Rivera')
        self.assertContains(month, 'data-poc-phone="555-0123"')
        self.assertContains(month, '>Frags</a>')

    def test_frag_selected_node_edit_validates_email(self):
        frag = MonthlyFlightFlow.objects.create(
            month=date(2026, 9, 1), flow_date=date(2026, 9, 21),
            node_type=MonthlyFlightFlow.FRAG, title='Night logistics', start_time=time(19, 30),
            poc_name='Alex Rivera', poc_phone='555-0123', poc_email='alex@example.com',
        )
        update_url = reverse('events:month-update-node')
        invalid = self.client.post(update_url, {
            'flow_id': frag.pk, **self.frag_data(poc_email='not-an-email'),
        })
        self.assertEqual(invalid.status_code, 400)

        updated = self.client.post(update_url, {
            'flow_id': frag.pk,
            **self.frag_data(title='Morning logistics', start_time='08:15', poc_name='Sam Lee'),
        })
        self.assertEqual(updated.status_code, 200)
        frag.refresh_from_db()
        self.assertEqual(frag.title, 'Morning logistics')
        self.assertEqual(frag.start_time, time(8, 15))
        self.assertEqual(frag.poc_name, 'Sam Lee')
        self.assertEqual(updated.json()['flow']['poc_email'], 'alex@example.com')
