"""
URL configuration for planner project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/6.0/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""

from django.contrib import admin
from django.contrib.auth.views import LogoutView, PasswordResetConfirmView, PasswordResetCompleteView, PasswordResetDoneView
from django.urls import include, path
from django.views.generic.base import RedirectView

from events.units import DEFAULT_UNIT, SCHEDULING_UNITS
from .auth import PlannerLoginView
from accounts.views import (
    AccessReviewView, AccountSettingsView, PlannerPasswordResetView,
    RegistrationView, SiteAccessView, UsernameRecoveryView, UsernameResetConfirmView,
)
from django.views.generic import TemplateView

urlpatterns = [
    path('login/', PlannerLoginView.as_view(), name='login'),
    path('logout/', LogoutView.as_view(http_method_names=['post', 'options']), name='logout'),
    path('register/', RegistrationView.as_view(), name='register'),
    path('settings/', AccountSettingsView.as_view(), name='account-settings'),
    path('settings/access/', AccessReviewView.as_view(), name='access-review'),
    path('site-access/', SiteAccessView.as_view(), name='site-access'),
    path('password-reset/', PlannerPasswordResetView.as_view(), name='password_reset'),
    path('password-reset/sent/', PasswordResetDoneView.as_view(template_name='accounts/recovery_sent.html'), name='password_reset_done'),
    path('password-reset/<uidb64>/<token>/', PasswordResetConfirmView.as_view(template_name='accounts/reset_confirm.html', extra_context={'page_title': 'New Password', 'submit_label': 'Save Password'}), name='password_reset_confirm'),
    path('password-reset/complete/', PasswordResetCompleteView.as_view(template_name='accounts/reset_complete.html'), name='password_reset_complete'),
    path('username-reset/', UsernameRecoveryView.as_view(), name='username_reset'),
    path('username-reset/sent/', TemplateView.as_view(template_name='accounts/recovery_sent.html'), name='username_reset_done'),
    path('username-reset/<uidb64>/<token>/', UsernameResetConfirmView.as_view(), name='username_reset_confirm'),
    path('username-reset/complete/', TemplateView.as_view(template_name='accounts/reset_complete.html'), name='username_reset_complete'),
    path("", include(("events.urls", "events"), namespace="events")),
    path("events/", RedirectView.as_view(url="/", query_string=True)),
    path("events/<path:path>", RedirectView.as_view(url="/%(path)s", query_string=True)),
    path("admin/", admin.site.urls),
]

urlpatterns += [
    path(f"units/{unit.slug}/", include(
        ("events.urls", "events"), namespace=unit.slug,
    ))
    for unit in SCHEDULING_UNITS if unit.slug != DEFAULT_UNIT
]
