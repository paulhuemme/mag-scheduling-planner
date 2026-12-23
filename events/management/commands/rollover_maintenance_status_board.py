from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone
from django.utils.dateparse import parse_date

from events.views import ensure_maintenance_status_board_for_date


class Command(BaseCommand):
    help = 'Copies the maintenance status board forward for the next day.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--date',
            help='Target board date in YYYY-MM-DD format. Defaults to tomorrow in the configured timezone.',
        )

    def handle(self, *args, **options):
        target_date = parse_date(options.get('date') or '')
        if target_date is None:
            target_date = timezone.localdate() + timedelta(days=1)
        source_date = target_date - timedelta(days=1)

        ensure_maintenance_status_board_for_date(source_date)
        after_statuses = ensure_maintenance_status_board_for_date(target_date, source_date=source_date)
        self.stdout.write(self.style.SUCCESS(
            f'Maintenance status board ready for {target_date.isoformat()} '
            f'from {source_date.isoformat()} with {len(after_statuses)} aircraft.'
        ))
