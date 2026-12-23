const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

const template = fs.readFileSync(path.resolve(__dirname, '../../events/templates/events/maintenance_control.html'), 'utf8');
const source = template.slice(template.indexOf('    function getNextPlanSlotTime('), template.indexOf('    initPlanSidebarToggles();'));

function harness() {
    const classes = () => ({values: new Set(), add(value) {this.values.add(value);}, remove(value) {this.values.delete(value);}});
    const row = {};
    const label = {textContent: ''};
    const handle = {disabled: false, captured: false,
        setPointerCapture() {this.captured = true;}, hasPointerCapture() {return this.captured;}, releasePointerCapture() {this.captured = false;}};
    const node = {dataset: {nodeId: '8', startTime: '08:00', endTime: '09:00'}, style: {gridColumn: '13 / span 4'},
        draggable: true, classList: classes(), closest: () => row, querySelector: () => label};
    const cells = ['08:00', '08:15', '08:30', '08:45', '09:00', '09:15', '09:30', '09:45'].map((time, index) => ({dataset: {time}, index: index + 13}));
    const requests = [], placed = [], errors = [];
    const context = {canEdit: true, resizeState: null, selectedPlanNode: node, planDate: '2026-10-18', resizeUrl: '/resize/',
        document: {body: {classList: classes()}}, window: {alert: message => errors.push(message)},
        board: {querySelectorAll: () => []},
        getPlanNodeRange: () => ({start: 13, span: 4}), getPlanCellIndex: (row, cell) => cell.index,
        restackPlanRow() {}, updatePlanNodeDetailPanel() {}, placePlanNode: node => placed.push(node),
        postForm: async (url, values) => { requests.push({url, values}); return {node: {id: 8}}; },
    };
    vm.createContext(context);
    vm.runInContext(source, context);
    const event = {pointerId: 1, target: {closest: () => handle}, preventDefault() {}, stopPropagation() {}};
    return {context, row, node, handle, cells, requests, placed, errors, event};
}

test('dragging the right edge extends the node and persists the new time', async () => {
    const h = harness();
    h.context.startPlanResize(h.node, h.event);
    assert.equal(h.handle.captured, true);
    assert.equal(h.node.draggable, false);
    h.context.previewPlanResize(h.cells[7]);
    assert.equal(h.node.style.gridColumn, '13 / span 8');
    assert.equal(h.node.dataset.endTime, '10:00');
    await h.context.finishPlanResize(false);
    assert.equal(h.requests.length, 1);
    assert.equal(h.requests[0].values.end_time, '10:00');
    assert.equal(h.requests[0].values.view_date, '2026-10-18');
    assert.equal(h.handle.captured, false);
    assert.equal(h.node.draggable, true);
    assert.equal(h.placed.length, 1);
});

test('shortening snaps to 15 minutes and never allows a zero-length node', async () => {
    const h = harness();
    h.context.startPlanResize(h.node, h.event);
    assert.equal(h.context.previewPlanResize({dataset: {time: '07:45'}, index: 12}), false);
    h.context.previewPlanResize(h.cells[0]);
    assert.equal(h.node.style.gridColumn, '13 / span 1');
    await h.context.finishPlanResize(false);
    assert.equal(h.requests[0].values.end_time, '08:15');
});

test('cancelling a mouse or touch resize restores its original span without saving', async () => {
    const h = harness();
    h.context.startPlanResize(h.node, h.event);
    h.context.previewPlanResize(h.cells[7]);
    await h.context.finishPlanResize(true);
    assert.equal(h.node.style.gridColumn, '13 / span 4');
    assert.equal(h.node.dataset.endTime, '09:00');
    assert.equal(h.requests.length, 0);
    assert.equal(h.handle.captured, false);
});

test('failed saves restore the node and allow retry', async () => {
    const h = harness();
    h.context.postForm = async () => {throw new Error('Save failed');};
    h.context.startPlanResize(h.node, h.event);
    h.context.previewPlanResize(h.cells[7]);
    await h.context.finishPlanResize(false);
    assert.equal(h.node.dataset.endTime, '09:00');
    assert.equal(h.node.draggable, true);
    assert.equal(h.handle.disabled, false);
    assert.deepEqual(h.errors, ['Save failed']);
    assert.equal(h.node.dataset.resizeSaving, undefined);
});

test('viewers, readiness markers and saving nodes cannot start a resize', () => {
    const h = harness();
    h.context.canEdit = false;
    h.context.startPlanResize(h.node, h.event);
    assert.equal(h.context.resizeState, null);
    h.context.canEdit = true;
    h.node.dataset.readinessNode = 'true';
    h.context.startPlanResize(h.node, h.event);
    assert.equal(h.context.resizeState, null);
    h.node.dataset.readinessNode = 'false';
    h.node.dataset.resizeSaving = 'true';
    h.context.startPlanResize(h.node, h.event);
    assert.equal(h.context.resizeState, null);
});

test('a node can resize to midnight, and no movement produces no save', async () => {
    const h = harness();
    assert.equal(h.context.getNextPlanSlotTime('23:45'), '00:00');
    h.context.startPlanResize(h.node, h.event);
    await h.context.finishPlanResize(false);
    assert.equal(h.requests.length, 0);
    assert.equal(h.node.draggable, true);
});
