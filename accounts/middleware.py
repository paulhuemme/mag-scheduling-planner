from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth import logout
from django.http import JsonResponse
from django.shortcuts import redirect
from django.urls import reverse

from .models import SiteSecuritySettings
from .permissions import can_manage_unit, has_site_access


class AccountAccessMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_view(self, request, view_func, view_args, view_kwargs):
        match = request.resolver_match
        if request.user.is_authenticated and not has_site_access(request.user):
            logout(request)
            messages.error(request, 'Your website access has not been approved. Contact the site administrator.')
            return redirect('login')
        request.can_manage_unit = can_manage_unit(request.user)
        security = SiteSecuritySettings.current()
        request.site_security = security
        if match.namespace == 'admin' and not request.user.is_authenticated:
            return redirect(reverse('login') + '?' + urlencode({'next': request.get_full_path()}))
        public_names = {
            'login', 'logout', 'register', 'site-access', 'password_reset',
            'password_reset_done', 'password_reset_confirm', 'password_reset_complete',
            'username_reset', 'username_reset_done', 'username_reset_confirm',
            'username_reset_complete',
        }
        if (
            request.user.is_authenticated and security.password_hash and not security.registration_only
            and request.session.get('site_password_revision') != security.revision
            and match.url_name not in public_names
        ):
            return redirect(reverse('site-access') + '?' + urlencode({'next': request.get_full_path()}))
        if (
            request.user.is_authenticated and match.app_name == 'events'
            and request.method not in ('GET', 'HEAD', 'OPTIONS')
            and not request.can_manage_unit
        ):
            return JsonResponse({'error': 'Approved admin access is required for this unit.'}, status=403)
