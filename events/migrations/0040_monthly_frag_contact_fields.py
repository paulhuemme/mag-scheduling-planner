from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('events', '0039_maintenanceaircraft_is_active'),
    ]

    operations = [
        migrations.AddField(
            model_name='monthlyflightflow',
            name='poc_name',
            field=models.CharField(blank=True, max_length=120),
        ),
        migrations.AddField(
            model_name='monthlyflightflow',
            name='poc_phone',
            field=models.CharField(blank=True, max_length=40),
        ),
        migrations.AddField(
            model_name='monthlyflightflow',
            name='poc_email',
            field=models.EmailField(blank=True, max_length=254),
        ),
        migrations.AlterField(
            model_name='monthlyflightflow',
            name='node_type',
            field=models.CharField(
                choices=[
                    ('flight_window', 'Flight Window'),
                    ('external_agency', 'External Agency'),
                    ('event', 'Exercise Node'),
                    ('exercise', 'Exercise Calendar'),
                    ('frag', 'Frag'),
                    ('custom', 'Custom Category'),
                ],
                default='flight_window',
                max_length=30,
            ),
        ),
    ]
