(function () {
    'use strict';
    window.FlightBulkEditor = {
        bind: function (options) {
            const status = options.root.querySelector('[data-bulk-status]');
            const changes = {};
            const save = window.createScheduleNodeAutoSave(async function (body) {
                status.textContent = 'Saving...';
                try {
                    const data = await options.post(options.url, body);
                    if (!data) { status.textContent = 'Could not save. Try again.'; return false; }
                    options.onSaved(data);
                    status.textContent = 'Updated ' + options.ids.length + ' flights.';
                    return true;
                } catch (error) {
                    status.textContent = 'Could not save. Try again.';
                    return false;
                }
            });
            function changed(control, immediate) {
                if (!control.checkValidity()) { status.textContent = 'Enter valid hours.'; return; }
                if (control.dataset.bulkField === 'code_id' && !control.value) return;
                if (['scl_configuration_id', 'scl_configuration_ids'].includes(control.dataset.bulkField) && control.value === '__keep__') return;
                if (control.dataset.bulkField === 'code_id') {
                    const code = (options.codes || []).find(item => String(item[0]) === control.value);
                    ['brief_hours', 'debrief_hours'].forEach(function (field, index) {
                        delete changes[field];
                        const input = options.root.querySelector('[data-bulk-field="' + field + '"]');
                        if (input && code) input.value = code[index + 2] || '0';
                    });
                }
                changes[control.dataset.bulkField] = control.value;
                const body = new URLSearchParams({assignment_ids: options.ids.join(','), date: options.date});
                Object.keys(changes).forEach(key => body.set(key, changes[key]));
                save(body, immediate);
            }
            options.root.querySelectorAll('[data-bulk-field]').forEach(function (control) {
                control.addEventListener('change', () => changed(control, true));
                if (control.tagName === 'INPUT') {
                    control.addEventListener('input', () => changed(control, false));
                    control.addEventListener('blur', () => { if (Object.prototype.hasOwnProperty.call(changes, control.dataset.bulkField)) changed(control, true); });
                }
            });
        },
    };
}());
