(function () {
    'use strict';

    function bind(form) {
        const frequency = form.querySelector('[data-node-recurrence="repeat"]');
        if (!frequency || frequency.dataset.bound === 'true') return;
        frequency.dataset.bound = 'true';
        const pattern = form.querySelector('[data-node-recurrence="repeat_monthly_pattern"]');
        const fields = Array.from(form.querySelectorAll('[data-node-recurrence]'));

        function visibility(field, visible) {
            const row = field.closest('.mb-3');
            field.disabled = !visible;
            if (!row) return;
            row.hidden = !visible;
            if (visible) row.style.removeProperty('display');
            else row.style.setProperty('display', 'none', 'important');
        }

        function update() {
            const enabled = frequency.value && frequency.value !== 'none';
            const monthly = frequency.value === 'monthly';
            const weekdayPattern = monthly && pattern && pattern.value === 'weekday';
            fields.forEach(function (field) {
                const name = field.dataset.nodeRecurrence;
                if (name === 'repeat') return;
                let visible = Boolean(enabled);
                if (name === 'repeat_weekday') visible = frequency.value === 'weekly';
                if (name === 'repeat_monthly_pattern') visible = monthly;
                if (name === 'repeat_day_of_month') visible = monthly && !weekdayPattern;
                if (name === 'repeat_monthly_week' || name === 'repeat_monthly_weekday') visible = weekdayPattern;
                visibility(field, visible);
            });
            form.querySelectorAll('[name="default_start_time"], [name="default_end_time"]').forEach(function (field) {
                visibility(field, !enabled);
            });
        }

        frequency.addEventListener('change', update);
        if (pattern) pattern.addEventListener('change', update);
        update();
    }

    window.NodeTemplateRecurrence = {bind: bind};
    document.addEventListener('DOMContentLoaded', function () {
        document.querySelectorAll('form').forEach(bind);
    });
}());
