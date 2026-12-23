from events.units import current_unit_slug

from .models import AccountProfile, UnitAdminAccess


def has_site_access(user):
    if not user or not user.is_authenticated or not user.is_active:
        return False
    if user.is_superuser:
        return True
    if not hasattr(user, '_planner_site_access'):
        status = AccountProfile.objects.filter(user=user).values_list('access_status', flat=True).first()
        # Accounts provisioned directly by an administrator may have no registration profile.
        user._planner_site_access = status is None or status == AccountProfile.APPROVED
    return user._planner_site_access


def can_manage_unit(user, unit=None):
    if not has_site_access(user):
        return False
    if user.is_superuser:
        return True
    unit = unit or current_unit_slug()
    if not hasattr(user, '_planner_admin_units'):
        user._planner_admin_units = set(UnitAdminAccess.objects.filter(
            user=user, status=UnitAdminAccess.APPROVED,
        ).values_list('unit', flat=True))
    return unit in user._planner_admin_units
