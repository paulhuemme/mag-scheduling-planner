const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const source = fs.readFileSync('events/templates/events/event_list.html', 'utf8');

test('SPINS dropdown uses titles, escapes text, and retains removed selections for clearing', () => {
    const context = {simulatorSpinsOptions: [['1', 'Instruments'], ['2', '<Training>']],
        escapeHtml: value => String(value).replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;').replaceAll('"', '&quot;')};
    vm.createContext(context);
    vm.runInContext(source.slice(source.indexOf('function buildSimulatorSpinsSelectHtml('), source.indexOf('function buildFlightSclSelectHtml(')), context);
    assert.match(context.buildSimulatorSpinsSelectHtml('1', ''), /value="1" selected>Instruments/);
    assert.match(context.buildSimulatorSpinsSelectHtml('', ''), /value="" selected>None/);
    assert.match(context.buildSimulatorSpinsSelectHtml('', ''), /&lt;Training&gt;/);
    assert.match(context.buildSimulatorSpinsSelectHtml('9', 'Old'), /value="9" selected disabled>Old \(removed\)/);
});

test('SPINS autosaves only the captured simulator and selected SPINS, including clearing', () => {
    const select = {value: '', addEventListener(type, callback) { this.change = callback; }};
    const calls = [];
    const context = {nodeDetailControls: {querySelector: () => select}, block: {dataset: {assignmentId: '17'}}, URLSearchParams,
        submitNodeChanges: body => calls.push(body.toString()),
        window: {createScheduleNodeAutoSave: save => (body, immediate) => { assert.equal(immediate, true); save(body); }}};
    vm.createContext(context);
    const start = source.indexOf("const spinsSelect = nodeDetailControls.querySelector('.pilot-detail-simulator-spins');");
    vm.runInContext(source.slice(start, source.indexOf('const consoleSelect =', start)), context);
    select.value = '1'; select.change();
    assert.equal(calls[0], 'assignment_id=17&simulator_spins_id=1');
    select.value = ''; select.change();
    assert.equal(calls[1], 'assignment_id=17&simulator_spins_id=');
});
