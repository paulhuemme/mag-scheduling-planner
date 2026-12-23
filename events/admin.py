from django.contrib import admin

from .models import AirspaceSubSelection, CurrencyRule, DefaultMeeting, Event, ExternalAgency, ExternalAgencyStatus, FlightAirportLocation, MaintenanceAircraft, MaintenanceAircraftDailyStatus, MaintenancePlanNode, MaintenancePlanTemplate, MonthlyFlightFlow, MonthlyNodeCategory, Personnel, PersonnelCategory, PersonnelQualification, PersonnelSubCategory, Pilot, ScheduleAssignment, ScheduleCode, WorkingFlightScheduleCell


@admin.register(Event)
class EventAdmin(admin.ModelAdmin):
    list_display = ('title', 'start_time', 'end_time', 'location', 'is_archived', 'archived_at', 'created_by')
    list_filter = ('is_archived', 'start_time')
    search_fields = ('title', 'description', 'location')


@admin.register(Pilot)
class PilotAdmin(admin.ModelAdmin):
    list_display = ('name', 'currency_valid_until', 'is_active', 'order', 'color')
    list_editable = ('currency_valid_until', 'is_active', 'order', 'color')
    search_fields = ('name',)
    ordering = ('order', 'name')


@admin.register(PersonnelCategory)
class PersonnelCategoryAdmin(admin.ModelAdmin):
    list_display = ('name', 'color', 'is_active', 'order')
    list_editable = ('color', 'is_active', 'order')
    search_fields = ('name',)
    ordering = ('order', 'name')


@admin.register(PersonnelSubCategory)
class PersonnelSubCategoryAdmin(admin.ModelAdmin):
    list_display = ('name', 'category', 'color', 'is_active', 'order')
    list_editable = ('color', 'is_active', 'order')
    list_filter = ('category', 'is_active')
    search_fields = ('name', 'category__name')
    ordering = ('category__order', 'order', 'name')


@admin.register(PersonnelQualification)
class PersonnelQualificationAdmin(admin.ModelAdmin):
    fields = ('category', 'name')
    list_display = ('category', 'name')
    list_filter = ('category',)
    search_fields = ('name', 'category__name')
    ordering = ('category__order', 'category__name', 'name')


@admin.register(Personnel)
class PersonnelAdmin(admin.ModelAdmin):
    list_display = ('name', 'category', 'subcategory', 'qualification', 'pilot', 'color', 'is_active', 'order')
    list_editable = ('category', 'subcategory', 'qualification', 'color', 'is_active', 'order')
    list_filter = ('category', 'subcategory', 'qualification', 'is_active')
    search_fields = ('name', 'category__name', 'subcategory__name', 'qualification__name', 'pilot__name')
    ordering = ('category__order', 'subcategory__order', 'order', 'name')


@admin.register(ScheduleCode)
class ScheduleCodeAdmin(admin.ModelAdmin):
    list_display = ('code', 'label', 'code_type', 'default_start_time', 'default_end_time', 'default_duration_minutes', 'location', 'is_active', 'order', 'color')
    list_editable = ('label', 'code_type', 'default_start_time', 'default_end_time', 'default_duration_minutes', 'location', 'is_active', 'order', 'color')
    list_filter = ('code_type', 'is_active')
    search_fields = ('code', 'label')
    ordering = ('code_type', 'order', 'code')


@admin.register(AirspaceSubSelection)
class AirspaceSubSelectionAdmin(admin.ModelAdmin):
    list_display = ('name', 'airspace', 'color', 'is_active', 'order')
    list_editable = ('color', 'is_active', 'order')
    list_filter = ('airspace', 'is_active')
    search_fields = ('name', 'airspace__label', 'airspace__code')
    ordering = ('airspace', 'order', 'name')


@admin.register(CurrencyRule)
class CurrencyRuleAdmin(admin.ModelAdmin):
    list_display = ('event_code', 'required_code', 'lookback_days', 'is_active', 'order')
    list_editable = ('required_code', 'lookback_days', 'is_active', 'order')
    list_filter = ('is_active', 'event_code')
    search_fields = ('event_code__code', 'required_code__code', 'notes')


@admin.register(FlightAirportLocation)
class FlightAirportLocationAdmin(admin.ModelAdmin):
    list_display = ('icao', 'name', 'is_active', 'order')
    list_editable = ('name', 'is_active', 'order')
    search_fields = ('icao', 'name')
    ordering = ('order', 'icao')


@admin.register(MonthlyFlightFlow)
class MonthlyFlightFlowAdmin(admin.ModelAdmin):
    list_display = ('flow_date', 'title', 'node_type', 'category', 'start_time', 'duration_minutes', 'wave_plan', 'order')
    list_editable = ('title', 'start_time', 'duration_minutes', 'wave_plan', 'order')
    list_filter = ('month', 'flow_date', 'node_type', 'category')
    search_fields = ('title', 'wave_plan', 'notes')
    ordering = ('month', 'flow_date', 'start_time', 'order')


@admin.register(MonthlyNodeCategory)
class MonthlyNodeCategoryAdmin(admin.ModelAdmin):
    list_display = ('name', 'color')
    list_editable = ('color',)
    search_fields = ('name',)
    ordering = ('name',)


@admin.register(ExternalAgency)
class ExternalAgencyAdmin(admin.ModelAdmin):
    list_display = ('name', 'shop', 'poc_name', 'poc_number', 'poc_email', 'is_active', 'order')
    list_editable = ('shop', 'poc_name', 'poc_number', 'poc_email', 'is_active', 'order')
    list_filter = ('shop', 'is_active')
    search_fields = ('name', 'poc_name', 'poc_email')
    ordering = ('shop', 'order', 'name')


@admin.register(ExternalAgencyStatus)
class ExternalAgencyStatusAdmin(admin.ModelAdmin):
    list_display = ('label', 'color', 'is_active', 'order')
    list_editable = ('color', 'is_active', 'order')
    search_fields = ('label',)
    ordering = ('order', 'label')


@admin.register(DefaultMeeting)
class DefaultMeetingAdmin(admin.ModelAdmin):
    list_display = ('title', 'recurrence', 'day_of_week', 'day_of_month', 'start_time', 'end_time', 'poc', 'is_active', 'order')
    list_editable = ('recurrence', 'day_of_week', 'day_of_month', 'start_time', 'end_time', 'is_active', 'order')
    list_filter = ('recurrence', 'is_active')
    search_fields = ('title', 'attendees', 'poc')


@admin.register(ScheduleAssignment)
class ScheduleAssignmentAdmin(admin.ModelAdmin):
    list_display = ('display_title', 'schedule_date', 'lane', 'start_time', 'end_time', 'pilot', 'code', 'brief_hours_override', 'debrief_hours_override', 'airspace_subselection', 'external_agency', 'external_status', 'meeting_poc')
    list_filter = ('schedule_date', 'lane', 'external_status', 'group_display')
    search_fields = ('title', 'pilot__name', 'code__code', 'code__label', 'external_agency__name', 'meeting_attendees', 'meeting_poc', 'notes')


@admin.register(WorkingFlightScheduleCell)
class WorkingFlightScheduleCellAdmin(admin.ModelAdmin):
    list_display = ('schedule_date', 'section', 'row_key', 'field_name', 'value', 'edited_by', 'updated_at')
    list_filter = ('schedule_date', 'section', 'updated_at')
    search_fields = ('row_key', 'field_name', 'original_value', 'value', 'edited_by__username')
    ordering = ('-schedule_date', 'section', 'row_key', 'field_name')


@admin.register(MaintenanceAircraft)
class MaintenanceAircraftAdmin(admin.ModelAdmin):
    list_display = ('side_number', 'bf', 'buno', 'state', 'location_key', 'loadout', 'last_flown', 'is_active', 'updated_at')
    list_editable = ('state', 'location_key', 'loadout', 'is_active')
    list_filter = ('state', 'location_key', 'is_active')
    search_fields = ('side_number', 'bf', 'buno', 'notes', 'loadout')
    ordering = ('order', 'side_number')


@admin.register(MaintenanceAircraftDailyStatus)
class MaintenanceAircraftDailyStatusAdmin(admin.ModelAdmin):
    list_display = ('board_date', 'side_number', 'bf', 'buno', 'state', 'location_key', 'last_flown', 'copied_from_date', 'updated_at')
    list_editable = ('state', 'location_key')
    list_filter = ('board_date', 'state', 'location_key', 'copied_from_date')
    search_fields = ('side_number', 'bf', 'buno', 'notes', 'loadout')
    ordering = ('-board_date', 'order', 'side_number')


@admin.register(MaintenancePlanNode)
class MaintenancePlanNodeAdmin(admin.ModelAdmin):
    list_display = ('display_title', 'plan_date', 'aircraft', 'start_time', 'end_time', 'template', 'code', 'updated_at')
    list_filter = ('plan_date', 'aircraft', 'template', 'code')
    search_fields = ('title', 'notes', 'aircraft__side_number', 'template__title', 'code__code', 'code__label')
    ordering = ('-plan_date', 'aircraft__order', 'start_time')


@admin.register(MaintenancePlanTemplate)
class MaintenancePlanTemplateAdmin(admin.ModelAdmin):
    list_display = ('title', 'default_duration_minutes', 'color', 'is_active', 'order')
    list_editable = ('default_duration_minutes', 'color', 'is_active', 'order')
    list_filter = ('is_active',)
    search_fields = ('title', 'notes')
    ordering = ('order', 'title')
