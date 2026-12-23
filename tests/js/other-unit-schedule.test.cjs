const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');
const script = fs.readFileSync(path.resolve(__dirname, '../../static/js/other-unit-schedule.js'), 'utf8');

function element() {
    return {dataset: {}, hidden: false, disabled: false, children: [], attrs: {}, handlers: {},
        style: {setProperty(name, value) {this[name] = value;}}, textContent: '',
        setAttribute(name, value) {this.attrs[name] = value;},
        addEventListener(name, fn) {this.handlers[name] = fn;},
        replaceChildren(...children) {this.children = children;}, append(...children) {this.children.push(...children);}};
}
function harness() {
    const toggle = element(), refresh = element(), status = element(), grid = element();
    grid.dataset.otherUnitLane = 'flights';
    const toolbar = element();
    toolbar.dataset = {unit: 'VMFA-121', date: '2026-12-18', url: '/schedule/other-unit/'};
    toolbar.querySelector = selector => selector.includes('toggle') ? toggle : selector.includes('refresh') ? refresh : status;
    let snapshot = {unit: 'VMFA-121', date: '2026-12-18', captured_at: '2026-12-18T01:02:03Z',
        lanes: [{key: 'flights', items: [{text: '<img onerror=alert(1)>', color: '#f0c04c', start: 13, span: 4, row: 1, start_time: '0800', end_time: '0900'}]}]};
    const calls = [];
    let fail = false;
    const context = {window: {location: {href: 'http://localhost/'}}, URL, document: {addEventListener() {}, createElement: element}};
    vm.runInNewContext(script, context);
    context.window.OtherUnitSchedule.bind(toolbar, {querySelectorAll: () => [grid]}, async (...args) => {
        calls.push(args);
        return {ok: !fail, json: async () => snapshot};
    });
    return {toggle, refresh, status, grid, calls, update(value) {snapshot = value;}, fail() {fail = true;},
        async click() {toggle.handlers.click(); await new Promise(resolve => setImmediate(resolve));},
        async reload() {await refresh.handlers.click();}};
}
test('toggle fetches an uncached snapshot and renders noneditable nodes with safe text', async () => {
    const h = harness();
    await h.click();
    assert.equal(h.calls[0][0], 'http://localhost/schedule/other-unit/?date=2026-12-18');
    assert.equal(h.calls[0][1].cache, 'no-store');
    assert.equal(h.toggle.attrs['aria-pressed'], 'true');
    const node = h.grid.children[0];
    assert.equal(node.className, 'other-unit-node');
    assert.equal(node.children[1].textContent, '<img onerror=alert(1)>');
    assert.equal(node.style.gridColumn, '13 / span 4');
    assert.equal(node.attrs.draggable, undefined);
    assert.match(h.status.textContent, /10:02:03 JST/);
});
test('hiding clears only ghost grids and re-enabling requests a fresh snapshot', async () => {
    const h = harness();
    await h.click(); await h.click();
    assert.equal(h.grid.children.length, 0);
    assert.equal(h.grid.hidden, true);
    assert.equal(h.toggle.attrs['aria-pressed'], 'false');
    await h.click();
    assert.equal(h.calls.length, 2);
});
test('refresh requests the latest data without toggling off', async () => {
    const h = harness();
    await h.click(); await h.reload();
    assert.equal(h.calls.length, 2);
    assert.equal(h.toggle.attrs['aria-pressed'], 'true');
});
test('empty snapshots hide empty grids and report no plans', async () => {
    const h = harness();
    h.update({unit: 'VMFA-121', date: '2026-12-18', captured_at: '2026-12-18T01:02:03Z', lanes: []});
    await h.click();
    assert.equal(h.grid.hidden, true);
    assert.match(h.status.textContent, /No plans/);
});
test('failed requests remain retryable; a failed refresh explicitly marks the old snapshot', async () => {
    const h = harness();
    await h.click(); h.fail(); await h.reload();
    assert.match(h.status.textContent, /Refresh failed/);
    assert.equal(h.grid.children.length, 1);
    assert.equal(h.toggle.disabled, false);
    const first = harness(); first.fail(); await first.click();
    assert.match(first.status.textContent, /Try again/);
    assert.equal(first.toggle.attrs['aria-pressed'], undefined);
});
test('wrong-date or wrong-unit responses cannot render into this schedule', async () => {
    const h = harness();
    h.update({unit: 'VMFA-242', date: '2026-12-19', lanes: []});
    await h.click();
    assert.equal(h.grid.children.length, 0);
    assert.match(h.status.textContent, /Could not load/);
});
