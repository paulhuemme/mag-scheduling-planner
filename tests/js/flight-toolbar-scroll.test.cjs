const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

const template = fs.readFileSync(path.resolve(__dirname, '../../events/templates/events/event_list.html'), 'utf8');
const start = template.indexOf('    function attachSchedulePan()');
const end = template.indexOf('    function attachAssignmentBlock(', start);

function harness() {
    const handlers = {};
    const zooms = [];
    const context = {
        scheduleBoard: {addEventListener: (name, callback) => { handlers[name] = callback; }},
        setScheduleZoom: value => zooms.push(value), scheduleZoom: 1, isPanning: false,
    };
    vm.createContext(context);
    vm.runInContext(template.slice(start, end), context);
    context.attachSchedulePan();
    return {handlers, zooms, context};
}

test('scrolling the flight action strip does not zoom the schedule', () => {
    const h = harness();
    const tools = {scrollWidth: 500, clientWidth: 120, scrollLeft: 0};
    let prevented = false;
    h.handlers.wheel({target: {closest: () => tools}, deltaX: 0, deltaY: 80, preventDefault: () => { prevented = true; }});
    assert.equal(tools.scrollLeft, 80);
    assert.equal(prevented, true);
    assert.deepEqual(h.zooms, []);
});

test('interacting with the action strip does not start dashboard panning', () => {
    const h = harness();
    h.handlers.mousedown({button: 0, target: {closest: () => ({})}, preventDefault: () => assert.fail('Toolbar interaction was intercepted')});
    assert.equal(h.context.isPanning, false);
});

test('wheel zoom on the schedule outside the toolbar still works', () => {
    const h = harness();
    let prevented = false;
    h.handlers.wheel({target: {closest: () => null}, deltaY: -20, preventDefault: () => { prevented = true; }});
    assert.deepEqual(h.zooms, [1.08]);
    assert.equal(prevented, true);
});
