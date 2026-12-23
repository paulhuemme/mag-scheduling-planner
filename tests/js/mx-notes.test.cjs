const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const source = fs.readFileSync('events/templates/events/maintenance_control.html', 'utf8');
const drag = source.slice(source.indexOf("board.addEventListener('dragstart'"), source.indexOf("board.addEventListener('dragend'"));
const dropStart = source.indexOf("board.addEventListener('drop'");
const drop = source.slice(dropStart, source.indexOf("board.addEventListener('pointerdown'", dropStart));

function harness(dataset) {
    const listeners = {}, requests = [], placed = [];
    const template = {dataset};
    const context = {
        board: {addEventListener: (name, callback) => {listeners[name] = callback;}},
        resizeState: null, dragPayload: null, planDate: '2026-12-18', dropUrl: '/drop/',
        getPlanDropTarget: () => ({row: {dataset: {aircraftId: '4'}}, cell: {dataset: {time: '08:00'}}}),
        clearPlanDropTargets() {},
        readPayload: () => context.dragPayload,
        postForm: async (url, values) => {requests.push({url, values}); return {node: {id: 5}};},
        placePlanNode: node => placed.push(node),
        window: {alert: message => {throw new Error(message);}},
    };
    vm.createContext(context);
    vm.runInContext(drag + drop, context);
    const event = {
        target: {closest: selector => selector === '.mx-plan-template-node' ? template : null},
        dataTransfer: {setData(type, value) {this.type = type; this.value = value;}},
        preventDefault() {},
    };
    return {context, listeners, requests, placed, event};
}

test('Notes drag payload reaches the existing MX drop endpoint with aircraft and time', async () => {
    const h = harness({nodeKind: 'notes'});
    h.listeners.dragstart(h.event);
    assert.equal(JSON.parse(h.event.dataTransfer.value).nodeKind, 'notes');
    h.listeners.drop(h.event);
    await new Promise(setImmediate);
    assert.equal(h.requests.length, 1);
    assert.equal(h.requests[0].values.node_kind, 'notes');
    assert.equal(h.requests[0].values.aircraft_id, '4');
    assert.equal(h.requests[0].values.start_time, '08:00');
    assert.equal(h.placed.length, 1);
});

test('categorized repair and readiness drags keep their existing payloads', async () => {
    for (const [dataset, key, value] of [
        [{templateId: '7'}, 'template_id', '7'],
        [{readinessKey: 'fmc'}, 'readiness_key', 'fmc'],
    ]) {
        const h = harness(dataset);
        h.listeners.dragstart(h.event);
        h.listeners.drop(h.event);
        await new Promise(setImmediate);
        assert.equal(h.requests[0].values[key], value);
        assert.equal(h.requests[0].values.node_kind, undefined);
    }
});

test('live Notes render the note text and retain delete and resize controls', () => {
    function element(tag) {
        return {tag, dataset: {}, children: [], attributes: {},
            style: {setProperty() {}}, appendChild(child) {this.children.push(child);},
            setAttribute(key, value) {this.attributes[key] = value;}};
    }
    const context = {canEdit: true, document: {createElement: element}};
    vm.createContext(context);
    vm.runInContext(source.slice(source.indexOf('function createPlanNode('), source.indexOf('function placePlanNode(')), context);
    const note = context.createPlanNode({id: 5, is_note: true, is_end_day: true, title: 'Notes', notes: 'Parts <pending>\nCall supply', start_index: 13, span: 4});
    assert.equal(note.dataset.noteNode, 'true');
    assert.equal(note.children[0].children[0].textContent, 'Parts <pending>\nCall supply');
    assert.ok(note.children.some(child => child.attributes['aria-label'] === 'Delete Notes'));
    assert.ok(note.children.some(child => child.attributes['aria-label'] === 'Resize Notes'));
    assert.equal(note.draggable, true);
});
