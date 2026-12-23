const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const source = fs.readFileSync('events/templates/events/event_list.html', 'utf8');

test('CONSOLE defaults to CIP and lists other pilots with escaped names', () => {
    const context = {pilots: [['', 'Name'], ['1', 'Robo'], ['2', 'Gump'], ['3', '<Decaf>']],
        escapeHtml: value => String(value).replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;').replaceAll('"', '&quot;')};
    vm.createContext(context);
    vm.runInContext(source.slice(source.indexOf('function buildSimulatorConsoleOptionsHtml('), source.indexOf('function buildSimulatorSpinsSelectHtml(')), context);
    const block = {dataset: {pilotId: '1', secondaryPilotId: '', simulatorConsoleOperatorId: ''}};
    let html = context.buildSimulatorConsoleOptionsHtml(block);
    assert.match(html, /value="" selected>CIP/);
    assert.doesNotMatch(html, /Robo/);
    assert.match(html, /Gump/);
    assert.match(html, /&lt;Decaf&gt;/);
    block.dataset.secondaryPilotId = '2';
    assert.doesNotMatch(context.buildSimulatorConsoleOptionsHtml(block), /Gump/);
    block.dataset.simulatorConsoleOperatorId = '8';
    block.dataset.simulatorConsoleOperatorName = 'Former operator';
    assert.match(context.buildSimulatorConsoleOptionsHtml(block), /value="8" selected disabled>Former operator \(unavailable\)/);
});

test('CONSOLE autosaves only the captured simulator and operator, including returning to CIP', () => {
    const select = {value: '', addEventListener(type, callback) { this.change = callback; }};
    const calls = [];
    const context = {nodeDetailControls: {querySelector: () => select}, block: {dataset: {assignmentId: '17'}}, URLSearchParams,
        submitNodeChanges: body => calls.push(body.toString()),
        window: {createScheduleNodeAutoSave: save => (body, immediate) => { assert.equal(immediate, true); save(body); }}};
    vm.createContext(context);
    const start = source.indexOf("const consoleSelect = nodeDetailControls.querySelector('.pilot-detail-simulator-console');", source.indexOf('function bindNodeAutoSaveControls('));
    vm.runInContext(source.slice(start, source.indexOf('const save = window.createScheduleNodeAutoSave', start)), context);
    select.value = '2'; select.change();
    assert.equal(calls[0], 'assignment_id=17&simulator_console_operator_id=2');
    select.value = ''; select.change();
    assert.equal(calls[1], 'assignment_id=17&simulator_console_operator_id=');
});
