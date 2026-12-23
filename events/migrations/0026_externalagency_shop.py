from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('events', '0025_schedulecode_s4_node_type'),
    ]

    operations = [
        migrations.AddField(
            model_name='externalagency',
            name='shop',
            field=models.CharField(
                choices=[('s3', 'S-3'), ('s4', 'S-4')],
                default='s3',
                max_length=10,
            ),
        ),
    ]
