from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from .models import MonthlyNodeCategory


class MonthlyCategoryNavigationTests(TestCase):
    def test_staff_uses_category_names_as_links_without_instructional_copy(self):
        user = get_user_model().objects.create_user(
            username='month-category-admin', password='test', is_staff=True, is_superuser=True,
        )
        self.client.force_login(user)
        category = MonthlyNodeCategory.objects.create(name='Operations')

        response = self.client.get(reverse('events:month'), {'month': '2026-09'})

        self.assertEqual(response.status_code, 200)
        for label, destination in (
            ('Exercise Calendar', f'{reverse("events:month-flows")}?month=2026-09&type=exercise'),
            ('Flows', f'{reverse("events:month-nodes")}?type=flight_window'),
            ('External Agencies', reverse('events:external-agencies')),
            ('Exercise Nodes', f'{reverse("events:month-nodes")}?type=event'),
            ('Operations', f'{reverse("events:month-nodes")}?type=custom&category={category.pk}'),
        ):
            self.assertContains(response, f'href="{destination}" class="btn events-month-category-link">{label}</a>')
        for old_copy in (
            'Drag a node onto a day of the month.',
            'Select a monthly node',
            'Click a node on the calendar to edit it here.',
            'Create / Edit Exercises',
            'Add / Remove Flow Nodes',
            'Add / Remove Agencies',
            'Add / Remove Exercise Nodes',
            'Add / Remove Operations Nodes',
        ):
            self.assertNotContains(response, old_copy)
