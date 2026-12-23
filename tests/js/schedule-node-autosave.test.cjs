const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

function harness() {
    const timers = new Map();
    const alerts = [];
    let nextTimer = 0;
    const window = {
        setTimeout: (callback) => { timers.set(++nextTimer, callback); return nextTimer; },
        clearTimeout: (id) => timers.delete(id),
        alert: (message) => alerts.push(message),
    };
    vm.runInNewContext(fs.readFileSync(path.resolve(__dirname, '../../static/js/schedule-node-autosave.js'), 'utf8'), {
        window, URLSearchParams,
    });
    return {
        create: window.createScheduleNodeAutoSave,
        alerts,
        tick: async () => {
            const callbacks = Array.from(timers.values());
            timers.clear();
            for (const callback of callbacks) await callback();
        },
    };
}

test('typing is debounced and captures values before the editor changes', async () => {
    const h = harness();
    const saved = [];
    const save = h.create(async (body) => { saved.push(body.toString()); return true; });
    const body = new URLSearchParams({assignment_id: '10', title: 'First'});
    save(body);
    body.set('title', 'Latest');
    save(body);
    body.set('assignment_id', '99');
    assert.deepEqual(saved, []);
    await h.tick();
    assert.deepEqual(saved, ['assignment_id=10&title=Latest']);
});

test('changes and blur save immediately without duplicate requests', async () => {
    const h = harness();
    const saved = [];
    const save = h.create(async (body) => { saved.push(body.toString()); return true; }, 'title=Old');
    save('title=New');
    await save('title=New', true);
    await save('title=New', true);
    await h.tick();
    assert.deepEqual(saved, ['title=New']);
});

test('in-flight saves are serialized and keep the newest queued edit', async () => {
    const h = harness();
    const saved = [];
    let finishFirst;
    const save = h.create(async (body) => {
        saved.push(body.toString());
        if (saved.length === 1) await new Promise((resolve) => { finishFirst = resolve; });
        return true;
    });
    const first = save('options=1', true);
    await save('options=1%2C2', true);
    await save('options=2', true);
    assert.deepEqual(saved, ['options=1']);
    finishFirst();
    await first;
    assert.deepEqual(saved, ['options=1', 'options=2']);
});

test('reverting during an in-flight save still restores the initial value', async () => {
    const h = harness();
    const saved = [];
    let finishFirst;
    const save = h.create(async (body) => {
        saved.push(body.toString());
        if (saved.length === 1) await new Promise((resolve) => { finishFirst = resolve; });
        return true;
    }, 'title=Original');
    const first = save('title=Changed', true);
    await save('title=Original', true);
    finishFirst();
    await first;
    assert.deepEqual(saved, ['title=Changed', 'title=Original']);
});

test('failed saves can be retried with the same value', async () => {
    const h = harness();
    let attempts = 0;
    const save = h.create(async () => ++attempts > 1);
    await save('title=Retry', true);
    await save('title=Retry', true);
    assert.equal(attempts, 2);
});

test('network errors show a failure and do not leave the queue stuck', async () => {
    const h = harness();
    let attempts = 0;
    const save = h.create(async () => {
        if (++attempts === 1) throw new Error('Network unavailable');
        return true;
    });
    await save('title=Retry', true);
    await save('title=Retry', true);
    assert.equal(h.alerts.length, 1);
    assert.equal(attempts, 2);
});
