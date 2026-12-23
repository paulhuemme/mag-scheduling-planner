from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('events', '0038_scheduleassignment_display_height_rows'),
    ]

    operations = [
        migrations.AddField(
            model_name='maintenanceaircraft',
            name='is_active',
            field=models.BooleanField(db_index=True, default=True),
        ),
    ]
