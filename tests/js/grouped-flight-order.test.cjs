const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

const template = fs.readFileSync(path.resolve(__dirname, '../../events/templates/events/event_list.html'), 'utf8');
const source = template.slice(template.indexOf('    function restackLane('), template.indexOf('    function compareStackGroups('));

function harness(overlay = false) {
    const blocks = [0, 1, 2].map((order) => ({
        dataset: {assignmentId: String(order + 1), groupKey: 'group', groupOrder: String(order),
            groupDisplay: overlay ? 'overlay' : 'stacked', qualificationRank: [5, 0, 3][order], verticalRow: '1'},
        style: {},
    }));
    const lane = {querySelectorAll: () => [blocks[2], blocks[0], blocks[1]], querySelector: () => null, style: {setProperty() {}}};
    const context = {compareStackGroups: () => 0, getGroupGridRange: () => ({start: 1, end: 5}),
        getBlockGridRowSpan: () => 1, findOpenStackRow: (placed, row) => row,
        setBlockGridRow: (block, row) => {block.row = row;}};
    vm.createContext(context);
    vm.runInContext(source, context);
    return {blocks, lane, restack: () => context.restackLane(lane)};
}

test('live pilot updates keep Robo, Gump and Sicario in the stored flight order', () => {
    const h = harness();
    h.restack();
    assert.deepEqual(h.blocks.map(block => block.row), [1, 2, 3]);
    h.blocks[1].dataset.qualificationRank = '9';
    h.blocks[2].dataset.qualificationRank = '10';
    h.restack();
    assert.deepEqual(h.blocks.map(block => block.row), [1, 2, 3]);
});

test('legacy tied group orders use assignment ID, not changing DOM or qualification order', () => {
    const h = harness();
    h.blocks.forEach(block => { delete block.dataset.groupOrder; });
    h.restack();
    assert.deepEqual(h.blocks.map(block => block.row), [1, 2, 3]);
});

test('overlay stacking also stays stable when pilot qualifications change', () => {
    const h = harness(true);
    h.restack();
    assert.deepEqual(h.blocks.map(block => block.style.zIndex), ['5', '6', '7']);
    h.blocks[0].dataset.qualificationRank = '100';
    h.restack();
    assert.deepEqual(h.blocks.map(block => block.style.zIndex), ['5', '6', '7']);
});

test('live upserts retain the group order supplied by the server', () => {
    const upsert = template.slice(template.indexOf('    function upsertScheduleBlock('), template.indexOf('    function upsertScheduleBlock(') + 6500);
    assert.match(upsert, /block\.dataset\.groupOrder = String\(item\.group_order \|\| 0\)/);
});
