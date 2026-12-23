from django.conf import settings
from django.db import migrations


def preserve_existing_accounts(apps, schema_editor):
    User = apps.get_model(*settings.AUTH_USER_MODEL.split('.'))
    Profile = apps.get_model('accounts', 'AccountProfile')
    Access = apps.get_model('accounts', 'UnitAdminAccess')
    database = schema_editor.connection.alias
    emails = set()
    for user in User.objects.using(database).order_by('pk'):
        email = (user.email or '').strip().lower()
        recovery_email = email if email and email not in emails else None
        if email:
            emails.add(email)
        Profile.objects.using(database).get_or_create(user_id=user.pk, defaults={'recovery_email': recovery_email})
        if user.is_staff and not user.is_superuser:
            Access.objects.using(database).get_or_create(user_id=user.pk, unit='vmfa-242', defaults={'status': 'approved'})


class Migration(migrations.Migration):
    dependencies = [('accounts', '0001_initial')]
    operations = [migrations.RunPython(preserve_existing_accounts, migrations.RunPython.noop)]
