from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('events', '0040_monthly_frag_contact_fields'),
    ]

    operations = [
        migrations.AddConstraint(
            model_name='monthlyflightflow',
            constraint=models.UniqueConstraint(
                condition=models.Q(node_type='flight_window'),
                fields=('flow_date',),
                name='unique_monthly_flight_flow_date',
            ),
        ),
    ]
