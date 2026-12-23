(function () {
    'use strict';

    window.createScheduleNodeAutoSave = function (save, initialBody) {
        let timer = null;
        let pending = null;
        let running = false;
        let saved = initialBody ? initialBody.toString() : null;

        async function flush() {
            window.clearTimeout(timer);
            if (running) {
                return;
            }
            running = true;
            try {
                while (pending !== null) {
                    const value = pending;
                    pending = null;
                    if (value === saved) {
                        continue;
                    }
                    try {
                        if (await save(new URLSearchParams(value))) {
                            saved = value;
                        }
                    } catch (error) {
                        window.alert('The schedule could not be saved. Please try again.');
                    }
                }
            } finally {
                running = false;
            }
        }

        return function (body, immediate) {
            // Capture this editor's values before selection or focus can change.
            pending = body.toString();
            window.clearTimeout(timer);
            if (immediate) {
                return flush();
            }
            timer = window.setTimeout(flush, 550);
        };
    };
}());
