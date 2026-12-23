from django.template.loader import render_to_string
from django.test import SimpleTestCase


class ProjectedAircraftDisplayTests(SimpleTestCase):
    def render_lane(self, key):
        return render_to_string('events/partials/schedule_lane.html', {
            'lane': {'key': key, 'label': key, 'row_count': 1, 'cells': [], 'items': []},
            'maintenance_aircraft_tally': {'pmc': 11, 'fmc': 12, 'flyable': 23},
            'maintenance_projected_aircraft_tally': {'pmc': 2, 'fmc': 3, 'flyable': 5},
        })

    def test_maintenance_lane_only_displays_projected_counts(self):
        html = self.render_lane('maintenance')

        self.assertIn('aria-label="Projected aircraft availability"', html)
        self.assertIn('<em>Projected</em>', html)
        self.assertIn('PMC 2</span>', html)
        self.assertIn('FMC 3</span>', html)
        self.assertIn('Flyable 5</strong>', html)
        self.assertNotIn('Current', html)
        self.assertNotIn('PMC 11', html)
        self.assertNotIn('FMC 12', html)
        self.assertNotIn('Flyable 23', html)
        self.assertNotIn('maintenance-availability-divider', html)

    def test_other_lanes_do_not_display_aircraft_counts(self):
        self.assertNotIn('maintenance-availability-tally', self.render_lane('flights'))
