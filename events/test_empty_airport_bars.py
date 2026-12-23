from datetime import date, time
from html.parser import HTMLParser
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from .models import ScheduleAssignment
from .units import unit_scope


class AirportBarElements(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.bars = {}
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if attrs.get('id') in ('pilotSunLine', 'pilotHourlyWeatherLine'):
            self.bars[attrs['id']] = attrs


class EmptyAirportBarTests(TestCase):
    day = date(2026, 10, 17)
    units = (('vmfa-242', 'events'), ('vmfa-121', 'vmfa-121'))

    def setUp(self):
        self.client.force_login(get_user_model().objects.create_superuser(username='airport-bars-admin'))
        self.enterContext(patch('events.views.get_tafs', return_value=({}, '')))
        self.enterContext(patch('events.views.build_hourly_forecasts_for_airports', side_effect=lambda day, airports: [
            {'icao': airport, 'hours': [{'time': '0900', 'weather': 'Clear', 'weather_icon': 'sun'}]}
            for airport in airports
        ]))

    def flight(self, **extra):
        return ScheduleAssignment.objects.create(
            schedule_date=self.day, lane=ScheduleAssignment.FLIGHTS, start_time=time(9), end_time=time(10), **extra,
        )

    def page(self, namespace):
        return self.client.get(reverse(f'{namespace}:home'), {'week': self.day.isoformat()})

    def test_empty_bars_are_hidden_without_placeholder_messages_in_both_units(self):
        for slug, namespace in self.units:
            with self.subTest(unit=slug), unit_scope(slug):
                self.flight()
                response = self.page(namespace)
                bars = AirportBarElements(response.content.decode()).bars
                self.assertEqual(len(bars), 2)
                self.assertTrue(all('hidden' in attrs for attrs in bars.values()))
                self.assertNotContains(response, 'Add airport locations to display sunrise and sunset.')
                self.assertNotContains(response, 'Add flight airfields to display hourly forecast icons.')

    def test_assigned_locations_keep_sunrise_and_weather_rows_visible(self):
        for slug, namespace in self.units:
            with self.subTest(unit=slug), unit_scope(slug):
                self.flight(departure_airport='RJOI')
                response = self.page(namespace)
                bars = AirportBarElements(response.content.decode()).bars
                self.assertEqual(len(bars), 2)
                self.assertTrue(all('hidden' not in attrs for attrs in bars.values()))
                self.assertContains(response, 'RJOI sunrise')
                self.assertContains(response, 'class="pilot-hourly-weather-airport">RJOI</span>')

    def test_adding_and_clearing_airfields_returns_live_visibility_updates(self):
        for slug, namespace in self.units:
            with self.subTest(unit=slug), unit_scope(slug):
                flight = self.flight()
                url = reverse(f'{namespace}:schedule-apply-node')
                response = self.client.post(url, {'assignment_id': flight.pk, 'departure_airport': 'RJOI'})
                self.assertEqual(response.status_code, 200)
                self.assertEqual([item['icao'] for item in response.json()['sun_events']], ['RJOI'])
                self.assertEqual([item['icao'] for item in response.json()['flight_weather_rows']], ['RJOI'])
                response = self.client.post(url, {'assignment_id': flight.pk, 'departure_airport': '', 'arrival_airport': ''})
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json()['sun_events'], [])
                self.assertEqual(response.json()['flight_weather_rows'], [])
                bars = AirportBarElements(self.page(namespace).content.decode()).bars
                self.assertTrue(all('hidden' in attrs for attrs in bars.values()))

    def test_deleting_last_flight_with_airfields_clears_bars_in_both_units(self):
        for slug, namespace in self.units:
            with self.subTest(unit=slug), unit_scope(slug):
                flight = self.flight(arrival_airport='RJOI')
                response = self.client.post(reverse(f'{namespace}:schedule-delete-node'), {'assignment_id': flight.pk})
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json()['sun_events'], [])
                self.assertEqual(response.json()['flight_weather_rows'], [])

    def test_deleting_one_flight_retains_bars_for_other_flight_locations(self):
        first = self.flight(departure_airport='RJOI')
        remaining = self.flight(arrival_airport='RJOI')
        response = self.client.post(reverse('events:schedule-delete-node'), {'assignment_id': first.pk})
        self.assertEqual(response.status_code, 200)
        self.assertEqual([item['icao'] for item in response.json()['sun_events']], ['RJOI'])
        self.assertEqual([item['icao'] for item in response.json()['flight_weather_rows']], ['RJOI'])
        self.assertTrue(ScheduleAssignment.objects.filter(pk=remaining.pk).exists())
