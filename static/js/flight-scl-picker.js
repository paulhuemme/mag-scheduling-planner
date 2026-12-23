(function () {
    'use strict';
    const escape = value => String(value).replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;').replaceAll('"', '&quot;');
    function html(options, selected, stored, mixed) {
        const selectedIds = new Set(selected.map(item => String(item[0])));
        const rows = options.map(item => [String(item[0]), item[1], false]);
        const activeIds = new Set(rows.map(item => item[0]));
        stored.forEach(item => { if (!activeIds.has(String(item[0]))) {
            rows.push([String(item[0]), item[1], true]);
            activeIds.add(String(item[0]));
        }});
        rows.sort((a, b) => a[1].localeCompare(b[1], 'en', {numeric: true}));
        const summary = mixed ? 'Mixed' : selected.map(item => item[1]).join(', ') || 'None';
        return '<fieldset class="pilot-detail-flight-codes pilot-detail-scl-picker"><legend>SCL</legend>' +
            '<input type="hidden" class="pilot-detail-flight-scl" value="' + escape(mixed ? '__keep__' : selected.map(item => item[0]).join(',')) + '">' +
            '<details class="pilot-detail-flight-code-dropdown"><summary title="' + escape(summary) + '" aria-label="SCL: ' + escape(summary) + '"><span>' + escape(summary) + '</span></summary>' +
            '<div class="pilot-detail-flight-code-menu"><div class="pilot-detail-flight-code-list">' + rows.map(item =>
                '<label><input type="checkbox" value="' + escape(item[0]) + '" data-scl-label="' + escape(item[1]) + '" data-scl-removed="' + item[2] + '"' +
                (selectedIds.has(item[0]) ? ' checked' : '') + (item[2] && !selectedIds.has(item[0]) ? ' disabled' : '') +
                '><span>' + escape(item[1]) + (item[2] ? ' (removed)' : '') + '</span></label>'
            ).join('') + '</div><button type="button" class="btn btn-sm btn-dark" data-scl-clear>Clear</button></div></details></fieldset>';
    }
    function bind(root) {
        root.querySelectorAll('.pilot-detail-scl-picker').forEach(picker => {
            const input = picker.querySelector('.pilot-detail-flight-scl');
            const summary = picker.querySelector('summary');
            const boxes = Array.from(picker.querySelectorAll('input[type="checkbox"]'));
            function changed() {
                boxes.filter(box => box.dataset.sclRemoved === 'true' && !box.checked).forEach(box => { box.disabled = true; });
                const selected = boxes.filter(box => box.checked);
                input.value = selected.map(box => box.value).join(',');
                const text = selected.map(box => box.dataset.sclLabel).join(', ') || 'None';
                summary.querySelector('span').textContent = text;
                summary.title = text;
                summary.setAttribute('aria-label', 'SCL: ' + text);
                input.dispatchEvent(new Event('change', {bubbles: true}));
            }
            boxes.forEach(box => box.addEventListener('change', changed));
            picker.querySelector('[data-scl-clear]').addEventListener('click', function () {
                boxes.forEach(box => { box.checked = false; });
                changed();
            });
        });
    }
    window.FlightSclPicker = {html: html, bind: bind};
}());
