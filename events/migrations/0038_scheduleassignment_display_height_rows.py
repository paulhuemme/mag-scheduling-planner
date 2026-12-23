from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('events', '0037_maintenanceaircraftdailystatus_and_more'),
    ]

    operations = [
        migrations.AddField(
            model_name='scheduleassignment',
            name='display_height_rows',
            field=models.PositiveSmallIntegerField(default=1),
        ),
    ]
