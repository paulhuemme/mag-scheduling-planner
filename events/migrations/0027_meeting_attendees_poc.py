from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('events', '0026_externalagency_shop'),
    ]

    operations = [
        migrations.AddField(
            model_name='defaultmeeting',
            name='attendees',
            field=models.TextField(blank=True),
        ),
        migrations.AddField(
            model_name='defaultmeeting',
            name='poc',
            field=models.CharField(blank=True, max_length=160),
        ),
        migrations.AddField(
            model_name='scheduleassignment',
            name='meeting_attendees',
            field=models.TextField(blank=True),
        ),
        migrations.AddField(
            model_name='scheduleassignment',
            name='meeting_poc',
            field=models.CharField(blank=True, max_length=160),
        ),
    ]
