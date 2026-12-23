from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ('accounts', '0002_existing_accounts'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        # Preserve existing accounts; future registrations start pending.
        migrations.AddField(
            model_name='accountprofile', name='access_status',
            field=models.CharField(
                choices=[('pending', 'Pending'), ('approved', 'Approved'), ('denied', 'Denied')],
                default='approved', max_length=12,
            ),
        ),
        migrations.AlterField(
            model_name='accountprofile', name='access_status',
            field=models.CharField(
                choices=[('pending', 'Pending'), ('approved', 'Approved'), ('denied', 'Denied')],
                default='pending', max_length=12,
            ),
        ),
        migrations.AddField(
            model_name='accountprofile', name='access_reviewed_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='accountprofile', name='access_reviewed_by',
            field=models.ForeignKey(
                blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL,
                related_name='reviewed_website_accounts', to=settings.AUTH_USER_MODEL,
            ),
        ),
    ]
