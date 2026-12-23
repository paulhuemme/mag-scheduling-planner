from django.core.exceptions import ValidationError
from django.db import models

from .units import UNIT_CHOICES, current_unit_slug


class CurrentUnit(models.Expression):
    # Model-choice querysets can be constructed before a request selects its unit.
    output_field = models.CharField()

    def as_sql(self, compiler, connection):
        return '%s', [current_unit_slug()]


class UnitManager(models.Manager):
    def get_queryset(self):
        return super().get_queryset().filter(unit=CurrentUnit())


class UnitScopedModel(models.Model):
    id = models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')
    unit = models.CharField(max_length=16, choices=UNIT_CHOICES, default=current_unit_slug, db_index=True, editable=False)
    objects = UnitManager()
    all_units = models.Manager()

    class Meta:
        abstract = True

    def validate_constraints(self, exclude=None):
        super().validate_constraints(exclude=set(exclude or ()) - {'unit'})

    def save(self, *args, **kwargs):
        if self.unit != current_unit_slug():
            raise ValidationError('This record belongs to another scheduling unit.')
        for field in self._meta.fields:
            if not isinstance(field, models.ForeignKey) or not issubclass(field.related_model, UnitScopedModel):
                continue
            related_id = getattr(self, field.attname)
            if related_id is None:
                continue
            if field.is_cached(self):
                related_unit = field.get_cached_value(self).unit
            else:
                related_unit = field.related_model.all_units.filter(pk=related_id).values_list('unit', flat=True).first()
            if related_unit != self.unit:
                raise ValidationError({field.name: 'Select a record from this scheduling unit.'})
        return super().save(*args, **kwargs)
