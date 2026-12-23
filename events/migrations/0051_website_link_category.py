from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('events', '0050_qualification_color_and_flight_codes')]

    operations = [
        migrations.AddField(
            model_name='websitelink',
            name='category',
            field=models.CharField(
                choices=[
                    ('general', 'General'), ('s1', 'S-1'), ('s2', 'S-2'), ('s3', 'S-3'),
                    ('s4', 'S-4'), ('s5', 'S-5'), ('s6', 'S-6'),
                    ('flight_operations', 'Flight Operations'), ('airspace', 'Airspace'),
                    ('maintenance', 'Maintenance'),
                ],
                default='general', max_length=24,
            ),
        ),
    ]
