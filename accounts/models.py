from django.conf import settings
from django.contrib.auth.hashers import check_password, make_password
from django.db import models

from events.units import UNIT_CHOICES


class AccountProfile(models.Model):
    PENDING = 'pending'
    APPROVED = 'approved'
    DENIED = 'denied'
    ACCESS_CHOICES = ((PENDING, 'Pending'), (APPROVED, 'Approved'), (DENIED, 'Denied'))

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='planner_profile')
    unit = models.CharField(max_length=16, choices=UNIT_CHOICES, blank=True)
    recovery_email = models.EmailField(unique=True, null=True, blank=True)
    access_status = models.CharField(max_length=12, choices=ACCESS_CHOICES, default=PENDING)
    access_reviewed_at = models.DateTimeField(null=True, blank=True)
    access_reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='reviewed_website_accounts',
    )


class UnitAdminAccess(models.Model):
    PENDING = 'pending'
    APPROVED = 'approved'
    DENIED = 'denied'
    STATUS_CHOICES = ((PENDING, 'Pending'), (APPROVED, 'Approved'), (DENIED, 'Denied'))

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='unit_access_requests')
    unit = models.CharField(max_length=16, choices=UNIT_CHOICES)
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default=PENDING)
    requested_at = models.DateTimeField(auto_now_add=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)
    reviewed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='reviewed_unit_requests')

    class Meta:
        constraints = [models.UniqueConstraint(fields=['user', 'unit'], name='unique_user_unit_access')]
        ordering = ['requested_at', 'pk']


class SiteSecuritySettings(models.Model):
    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    password_hash = models.CharField(max_length=256, blank=True)
    revision = models.PositiveIntegerField(default=0)
    registration_only = models.BooleanField(default=False)

    def set_password(self, password):
        self.password_hash = make_password(password)
        self.revision += 1

    def check_password(self, password):
        return bool(self.password_hash) and check_password(password, self.password_hash)

    @classmethod
    def current(cls):
        return cls.objects.filter(pk=1).first() or cls()
