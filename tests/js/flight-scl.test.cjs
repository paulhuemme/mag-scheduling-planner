const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const source = fs.readFileSync('events/templates/events/event_list.html', 'utf8');
const pickerSource = fs.readFileSync('static/js/flight-scl-picker.js', 'utf8');

function picker() {
    const context = {window: {}, Set, Event};
    vm.runInNewContext(pickerSource, context);
    return context.window.FlightSclPicker;
}

test('SCL dropdown supports several checked configurations, escapes labels, and has a clear action', () => {
    const html = picker().html([['1', 'P/Q'], ['2', '<M24>']], [['1', 'P/Q'], ['2', '<M24>']], [], false);
    assert.match(html, /SCL: P\/Q, &lt;M24&gt;/);
    assert.match(html, /value="1,2"/);
    assert.equal((html.match(/ checked/g) || []).length, 2);
    assert.match(html, /data-scl-clear/);
    assert.doesNotMatch(html, /<M24>/);
    assert.match(picker().html([], [], [], false), /SCL: None/);
});

test('removed selections stay visible for removal while mixed bulk selections remain unchanged until edited', () => {
    const selected = picker().html([], [['9', 'OLD']], [['9', 'OLD']], false);
    assert.match(selected, /data-scl-removed="true" checked>/);
    assert.match(selected, /OLD \(removed\)/);
    const mixed = picker().html([], [], [['9', 'OLD']], true);
    assert.match(mixed, /value="__keep__"/);
    assert.match(mixed, /SCL: Mixed/);
    assert.match(mixed, /data-scl-removed="true" disabled>/);
});

test('the picker sends the complete set after each change and clearing, and updates its compact summary', () => {
    const calls = [];
    const boxes = ['P/Q', 'M24'].map((label, index) => ({value: String(index + 1), checked: index === 0,
        dataset: {sclLabel: label, sclRemoved: 'false'}, addEventListener(type, fn) {this.change = fn;}}));
    const input = {value: '1', dispatchEvent() {calls.push(this.value);}};
    const span = {textContent: 'P/Q'};
    const summary = {querySelector: () => span, setAttribute() {}};
    const clear = {addEventListener(type, fn) {this.click = fn;}};
    const root = {querySelectorAll: () => [{querySelector: selector => selector === 'summary' ? summary : selector === '[data-scl-clear]' ? clear : input,
        querySelectorAll: () => boxes}]};
    picker().bind(root);
    boxes[1].checked = true; boxes[1].change();
    assert.equal(calls[0], '1,2');
    assert.equal(span.textContent, 'P/Q, M24');
    boxes[0].checked = false; boxes[0].change();
    assert.equal(calls[1], '2');
    clear.click();
    assert.equal(calls[2], '');
    assert.equal(span.textContent, 'None');
});

test('single-flight SCL changes autosave only the captured flight and complete configuration set', () => {
    const select = {value: '', addEventListener(type, callback) {this.change = callback;}};
    const calls = [];
    const context = {nodeDetailControls: {querySelector: () => select}, block: {dataset: {assignmentId: '17'}}, URLSearchParams,
        submitNodeChanges: body => calls.push(body.toString()),
        window: {createScheduleNodeAutoSave: save => (body, immediate) => {assert.equal(immediate, true); save(body);}}};
    vm.createContext(context);
    const start = source.indexOf("const sclSelect = nodeDetailControls.querySelector('.pilot-detail-flight-scl');");
    vm.runInContext(source.slice(start, source.indexOf('const flightCodeSelect =', start)), context);
    select.value = '1,2'; select.change();
    assert.equal(calls[0], 'assignment_id=17&scl_configuration_ids=1%2C2');
    select.value = ''; select.change();
    assert.equal(calls[1], 'assignment_id=17&scl_configuration_ids=');
});
