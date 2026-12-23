from datetime import datetime, time, timedelta

from django.contrib.auth.mixins import LoginRequiredMixin
from django.db import transaction
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, render
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.views import View

from accounts.permissions import can_manage_unit
from .currency import annual_status, code_groups, completed_history, total_hours
from .currency_forms import CodeGroupForm, PilotCurrencyProfileForm, PolicyForm, RequirementFormSet, TrainingRecordForm
from .models import CurrencyCodeGroup, CurrencyPolicy, Pilot, PilotCurrencyProfile, PilotTrainingRecord, flight_code_sort_key
from .units import redirect, reverse


class CurrencyPolicyManageView(LoginRequiredMixin, View):
    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated and not can_manage_unit(request.user):
            return JsonResponse({'error': 'Approved unit admin access is required.'}, status=403)
        return super().dispatch(request, *args, **kwargs)

    def get(self, request):
        policy = get_object_or_404(CurrencyPolicy, pk=request.GET['policy']) if request.GET.get('policy') else CurrencyPolicy()
        return self.render_forms(request, PolicyForm(instance=policy), RequirementFormSet(instance=policy, prefix='requirements'))

    def post(self, request):
        policy = get_object_or_404(CurrencyPolicy, pk=request.POST['policy_id']) if request.POST.get('policy_id') else CurrencyPolicy()
        form = PolicyForm(request.POST, instance=policy)
        requirements = RequirementFormSet(request.POST, instance=policy, prefix='requirements')
        valid_form, valid_requirements = form.is_valid(), requirements.is_valid()
        if valid_form and valid_requirements:
            if form.cleaned_data['min_inactive_days'] is None:
                for item in requirements:
                    if item.cleaned_data and not item.cleaned_data.get('DELETE') and not item.cleaned_data.get('lookback_days'):
                        item.add_error('lookback_days', 'Set a lookback window or an inactivity range.')
                        valid_requirements = False
            if valid_requirements:
                with transaction.atomic():
                    form.save()
                    requirements.save()
                return redirect('events:currency-rules')
        return self.render_forms(request, form, requirements)

    @staticmethod
    def render_forms(request, form, requirements):
        return render(request, 'events/currency_policy.html', {'policy_form': form, 'requirements': requirements})


class CurrencyCodeGroupsView(LoginRequiredMixin, View):
    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated and not can_manage_unit(request.user):
            return JsonResponse({'error': 'Approved unit admin access is required.'}, status=403)
        return super().dispatch(request, *args, **kwargs)

    def get(self, request):
        group = CurrencyCodeGroup.objects.filter(key=request.GET.get('group', '')).first()
        return self.render_form(request, CodeGroupForm(instance=group))

    def post(self, request):
        group = CurrencyCodeGroup.objects.filter(key=request.POST.get('key', '')).first()
        form = CodeGroupForm(request.POST, instance=group)
        if form.is_valid():
            form.save()
            return redirect('events:currency-code-groups')
        return self.render_form(request, form)

    @staticmethod
    def render_form(request, form):
        return render(request, 'events/currency_code_groups.html', {'group_form': form,
            'code_groups': CurrencyCodeGroup.objects.prefetch_related('codes')})


class PilotCurrencyView(LoginRequiredMixin, View):
    def get(self, request):
        pilot = get_object_or_404(Pilot, pk=request.GET['pilot'], is_active=True) if request.GET.get('pilot') else None
        return self.render_page(request, pilot)

    def post(self, request):
        if not can_manage_unit(request.user):
            return JsonResponse({'error': 'Approved unit admin access is required.'}, status=403)
        pilot = get_object_or_404(Pilot, pk=request.POST.get('pilot'), is_active=True)
        action = request.POST.get('action')
        if action == 'delete_record':
            get_object_or_404(PilotTrainingRecord, pk=request.POST.get('record_id'), pilot=pilot).delete()
            return redirect(reverse('events:pilot-currency') + f'?pilot={pilot.pk}')
        if action == 'profile':
            profile = PilotCurrencyProfile.objects.filter(pilot=pilot).first() or PilotCurrencyProfile(pilot=pilot)
            form = PilotCurrencyProfileForm(request.POST, instance=profile, prefix='profile')
            if form.is_valid():
                form.save()
                return redirect(reverse('events:pilot-currency') + f'?pilot={pilot.pk}')
            return self.render_page(request, pilot, profile_form=form)
        if action == 'record':
            record = get_object_or_404(PilotTrainingRecord, pk=request.POST['record_id'], pilot=pilot) if request.POST.get('record_id') else None
            form = TrainingRecordForm(request.POST, instance=record)
            if form.is_valid():
                item = form.save(commit=False)
                item.created_by = request.user
                item.save()
                form.save_m2m()
                return redirect(reverse('events:pilot-currency') + f'?pilot={pilot.pk}')
            return self.render_page(request, pilot, record_form=form)
        raise Http404('Action not found.')

    @staticmethod
    def render_page(request, pilot, profile_form=None, record_form=None):
        selected_date = parse_date(request.GET.get('date', '')) or timezone.localdate()
        pilots = list(Pilot.objects.filter(is_active=True))
        profiles = {item.pilot_id: item for item in PilotCurrencyProfile.objects.all()}
        when = datetime.combine(selected_date + timedelta(days=1), time.min)
        histories = completed_history([item.pk for item in pilots], when, code_groups())
        statuses = [{'pilot': item, 'hours': total_hours(profiles.get(item.pk), histories[item.pk], when),
                     'checks': annual_status(item, profiles.get(item.pk), histories[item.pk], selected_date)} for item in pilots]
        profile = profiles.get(pilot.pk) if pilot else None
        if pilot and record_form is None and request.GET.get('record') and can_manage_unit(request.user):
            record_form = TrainingRecordForm(instance=get_object_or_404(PilotTrainingRecord, pk=request.GET['record'], pilot=pilot))
        return render(request, 'events/pilot_currency.html', {'statuses': statuses, 'selected_date': selected_date, 'selected_pilot': pilot,
            'profile_form': profile_form if profile_form is not None else PilotCurrencyProfileForm(instance=profile, prefix='profile'),
            'record_form': record_form if record_form is not None else TrainingRecordForm(initial={'pilot': pilot.pk if pilot else None}),
            'history_rows': [dict(item, code_labels=', '.join(sorted(item['code_texts'], key=flight_code_sort_key)))
                             for item in reversed(histories.get(pilot.pk, []))] if pilot else [],
            'can_edit_currency': can_manage_unit(request.user)})
