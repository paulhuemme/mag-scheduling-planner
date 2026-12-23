const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

const template = fs.readFileSync(path.resolve(__dirname, '../../events/templates/events/event_list.html'), 'utf8');
const start = template.indexOf('    function updateTimelineStickyOffset()');
const end = template.indexOf('\n});', start);

test('schedule headings use the visible board width and update after resizing', () => {
    const properties = {};
    const board = {clientWidth: 672, style: {setProperty: (key, value) => { properties[key] = value; }}};
    const toolbar = {getBoundingClientRect: () => ({height: 46.2})};
    const observed = [];
    const handlers = {};
    let resize;
    const context = {
        scheduleBoard: board, toolbar,
        window: {ResizeObserver: true, addEventListener: (name, callback) => { handlers[name] = callback; }},
        ResizeObserver: function (callback) { resize = callback; this.observe = target => observed.push(target); },
    };
    vm.runInNewContext(template.slice(start, end), context);
    assert.equal(properties['--schedule-header-width'], '672px');
    assert.equal(properties['--pilot-timeline-sticky-top'], '47px');
    assert.deepEqual(observed, [toolbar, board]);
    board.clientWidth = 1000;
    resize();
    assert.equal(properties['--schedule-header-width'], '1000px');
    board.clientWidth = 320;
    handlers.resize();
    assert.equal(properties['--schedule-header-width'], '320px');
});
