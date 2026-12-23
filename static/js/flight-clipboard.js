(function (root) {
    'use strict';

    function isFlight(block) {
        return block.dataset.lane === 'flights'
            && !block.dataset.externalAgencyId
            && block.dataset.isNotesNode !== 'true'
            && (!block.dataset.codeType || block.dataset.codeType === 'event');
    }

    function isEditing(target) {
        return Boolean(target && target.closest('input, textarea, select, [contenteditable="true"], [contenteditable=""]'));
    }

    function pasteDestination(date, time) {
        // Treat schedule dates as calendar values, independent of the browser's time zone.
        const destination = new Date(date + 'T' + time + ':00Z');
        destination.setUTCHours(destination.getUTCHours() + 1);
        const value = destination.toISOString();
        return {date: value.slice(0, 10), time: value.slice(11, 16)};
    }

    function create(options) {
        const copyButton = options.copyButton;
        const pasteButton = options.pasteButton;
        if (!copyButton || !pasteButton) return {selectionChanged: function () {}};
        let clipboard = null;
        let busy = false;
        try {
            clipboard = JSON.parse(sessionStorage.getItem(options.storageKey));
            if (!clipboard || typeof clipboard.token !== 'string' || !clipboard.count) clipboard = null;
        } catch (error) {
            clipboard = null;
        }

        function selectionChanged() {
            const blocks = options.selectedBlocks();
            copyButton.disabled = busy || !blocks.length || !blocks.every(isFlight);
            pasteButton.disabled = busy || !clipboard;
        }

        async function copy() {
            selectionChanged();
            if (copyButton.disabled) return;
            const body = new URLSearchParams();
            body.set('assignment_ids', options.selectedBlocks().map(function (block) { return block.dataset.assignmentId; }).join(','));
            busy = true;
            selectionChanged();
            try {
                const data = await options.post(options.copyUrl, body);
                if (!data) return;
                clipboard = data;
                try { sessionStorage.setItem(options.storageKey, JSON.stringify(data)); } catch (error) { /* In-memory copying still works. */ }
                options.status.textContent = 'Copied ' + data.count + (data.count === 1 ? ' flight.' : ' flights.');
            } catch (error) {
                options.status.textContent = 'Copy failed. Try again.';
            } finally {
                busy = false;
                selectionChanged();
            }
        }

        async function paste() {
            if (busy || !clipboard) return;
            busy = true;
            selectionChanged();
            try {
                const destination = pasteDestination(options.date, clipboard.time);
                const body = new URLSearchParams();
                body.set('token', clipboard.token);
                body.set('date', destination.date);
                body.set('time', destination.time);
                const data = await options.post(options.pasteUrl, body);
                if (!data) return;
                options.onPaste(data);
                options.status.textContent = 'Pasted ' + clipboard.count + (clipboard.count === 1 ? ' flight.' : ' flights.');
            } catch (error) {
                options.status.textContent = 'Paste failed. Try again.';
            } finally {
                busy = false;
                selectionChanged();
            }
        }
        copyButton.addEventListener('click', copy);
        pasteButton.addEventListener('click', paste);
        document.addEventListener('keydown', function (event) {
            if (!(event.ctrlKey || event.metaKey) || event.altKey || event.shiftKey || isEditing(event.target)) return;
            if (String(window.getSelection()).trim()) return;
            const key = event.key.toLowerCase();
            if (key === 'c' && !copyButton.disabled) {
                event.preventDefault();
                copy();
            } else if (key === 'v' && !pasteButton.disabled) {
                event.preventDefault();
                paste();
            }
        });
        selectionChanged();
        return {selectionChanged: selectionChanged};
    }

    root.FlightClipboard = {create: create, isFlight: isFlight, isEditing: isEditing, pasteDestination: pasteDestination};
    if (typeof module !== 'undefined') module.exports = root.FlightClipboard;
})(typeof window !== 'undefined' ? window : globalThis);
