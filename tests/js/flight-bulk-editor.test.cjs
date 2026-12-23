const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const test = require('node:test');
const source = fs.readFileSync(path.resolve(__dirname, '../../static/js/flight-bulk-editor.js'), 'utf8');

function harness() {
    const status = {textContent: ''};
    const fields = {};
    ['code_id', 'brief_hours', 'debrief_hours', 'departure_airport', 'scl_configuration_id', 'scl_configuration_ids'].forEach(name => {
        fields[name] = {dataset: {bulkField: name}, value: '', tagName: name.endsWith('_hours') ? 'INPUT' : 'SELECT',
            valid: true, checkValidity() {return this.valid;}, handlers: {}, addEventListener(event, fn) {this.handlers[event] = fn;}};
    });
    const calls = [];
    let pending, callback, fail = false, updated = 0;
    const context = {URLSearchParams, window: {createScheduleNodeAutoSave(save) {
        callback = save;
        return (body, immediate) => {pending = body.toString(); if (immediate) return callback(new URLSearchParams(pending));};
    }}};
    vm.runInNewContext(source, context);
    context.window.FlightBulkEditor.bind({root: {
        querySelector: selector => selector === '[data-bulk-status]' ? status : fields[selector.match(/="([^"]+)"/)[1]],
        querySelectorAll: () => Object.values(fields)},
        codes: [['20', '2103', '1.5', '0.5'], ['21', '2201', '2', '1']],
        ids: ['3', '7'], date: '2026-12-18', url: '/bulk/',
        post: async (url, body) => {calls.push(body.toString()); return fail ? null : {items: []};},
        onSaved: () => updated++,
    });
    return {fields, status, calls, updated: () => updated, fail: () => {fail = true;},
        change: async (name, value, event = 'change') => {
            fields[name].value = value; fields[name].handlers[event]();
            await new Promise(resolve => setImmediate(resolve));
        }, flush: () => callback(new URLSearchParams(pending))};
}
test('a changed field targets the captured selection without submitting untouched controls', async () => {
    const h = harness(); await h.change('code_id', '20');
    const body = new URLSearchParams(h.calls[0]);
    assert.equal(body.get('assignment_ids'), '3,7');
    assert.equal(body.get('code_id'), '20');
    assert.equal(body.has('brief_hours'), false);
    assert.equal(h.updated(), 1);
});
test('debounced typing and later changes retain all explicitly changed fields', async () => {
    const h = harness(); await h.change('brief_hours', '0.5', 'input');
    assert.equal(h.calls.length, 0);
    await h.change('departure_airport', 'RJOI');
    const body = new URLSearchParams(h.calls[0]);
    assert.equal(body.get('brief_hours'), '0.5');
    assert.equal(body.get('departure_airport'), 'RJOI');
});
test('invalid numeric values do not post; failures remain retryable', async () => {
    const h = harness(); h.fields.brief_hours.valid = false;
    await h.change('brief_hours', '-1');
    assert.equal(h.calls.length, 0);
    h.fail(); await h.change('code_id', '20');
    assert.match(h.status.textContent, /Try again/);
});
test('the blank code placeholder is not a destructive clear operation', async () => {
    const h = harness(); await h.change('code_id', '');
    assert.equal(h.calls.length, 0);
});
test('SCL bulk selection skips Mixed and saves or clears only an explicit choice', async () => {
    const h = harness();
    await h.change('scl_configuration_id', '__keep__');
    assert.equal(h.calls.length, 0);
    await h.change('scl_configuration_id', '8');
    assert.equal(new URLSearchParams(h.calls.at(-1)).get('scl_configuration_id'), '8');
    await h.change('scl_configuration_id', '');
    const body = new URLSearchParams(h.calls.at(-1));
    assert.equal(body.get('scl_configuration_id'), '');
    assert.equal(body.has('code_id'), false);
});

test('multiple SCL bulk choices submit the full set and preserve untouched flight fields', async () => {
    const h = harness();
    await h.change('scl_configuration_ids', '__keep__');
    assert.equal(h.calls.length, 0);
    await h.change('scl_configuration_ids', '8,9');
    let body = new URLSearchParams(h.calls.at(-1));
    assert.equal(body.get('scl_configuration_ids'), '8,9');
    assert.equal(body.has('code_id'), false);
    assert.equal(body.has('brief_hours'), false);
    await h.change('scl_configuration_ids', '');
    body = new URLSearchParams(h.calls.at(-1));
    assert.equal(body.get('scl_configuration_ids'), '');
});
test('selecting a code refreshes brief and debrief inputs and clears earlier hours from the queued patch', async () => {
    const h = harness();
    await h.change('brief_hours', '0');
    await h.change('debrief_hours', '0');
    await h.change('code_id', '20');
    const body = new URLSearchParams(h.calls.at(-1));
    assert.equal(body.get('code_id'), '20');
    assert.equal(body.has('brief_hours'), false);
    assert.equal(body.has('debrief_hours'), false);
    assert.equal(h.fields.brief_hours.value, '1.5');
    assert.equal(h.fields.debrief_hours.value, '0.5');
    await h.change('brief_hours', '0.7');
    assert.equal(new URLSearchParams(h.calls.at(-1)).get('brief_hours'), '0.7');
    await h.change('code_id', '21');
    assert.equal(h.fields.brief_hours.value, '2');
    assert.equal(h.fields.debrief_hours.value, '1');
    assert.equal(new URLSearchParams(h.calls.at(-1)).has('brief_hours'), false);
});
