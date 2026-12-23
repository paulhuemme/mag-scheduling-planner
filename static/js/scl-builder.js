(function () {
    'use strict';
    function bind(form) {
        const code = form.querySelector('[data-scl-code]');
        form.querySelectorAll('[data-scl-insert]').forEach(function (select) {
            select.addEventListener('change', function () {
                if (!select.value) return;
                const start = code.selectionStart == null ? code.value.length : code.selectionStart;
                const end = code.selectionEnd == null ? start : code.selectionEnd;
                const next = code.value.slice(0, start) + select.value + code.value.slice(end);
                if (next.length > code.maxLength) { select.value = ''; return; }
                const caret = start + select.value.length;
                code.value = next;
                select.value = '';
                code.focus();
                code.setSelectionRange(caret, caret);
                code.dispatchEvent(new Event('input', {bubbles: true}));
            });
        });
    }
    window.SCLBuilder = {bind: bind};
    document.addEventListener('DOMContentLoaded', function () {
        document.querySelectorAll('[data-scl-builder]').forEach(bind);
    });
}());
