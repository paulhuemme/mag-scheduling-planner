const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const test = require('node:test');
const template = fs.readFileSync(path.resolve(__dirname, '../../events/templates/events/working_flight_schedule.html'), 'utf8');
const start = template.indexOf('    async function saveCell(');
const end = template.indexOf('    function bindWorkingTextCells(', start);

function harness(data, ok = true) {
    const footer = {innerHTML: 'Previous rows'};
    const select = {value: '123'};
    const cell = {dataset: {field: 'aircraft', section: 'flights', rowKey: 'flight-1', originalValue: ''},
        classList: {toggle() {}}, querySelector: () => select};
    const calls = [], rebound = [];
    const context = {URLSearchParams, csrfToken: 'test', scheduleDate: '2026-12-18', updateUrl: '/cell/',
        normalizeCellText: value => String(value || '').trim(), getCellValue: () => select.value,
        setStatus() {}, updateRelatedCells() {}, bindWorkingTextCells: node => rebound.push(node),
        document: {getElementById: () => footer},
        fetch: async (url, options) => {calls.push(options); return {ok, json: async () => data};},
    };
    vm.runInNewContext(template.slice(start, end), context);
    return {footer, calls, rebound, save: () => context.saveCell(cell)};
}
test('aircraft selections update the footer immediately and bind retained manual cells', async () => {
    const h = harness({ok: true, edited: true, value: '123', aircraft_rows_html: '<tr><td>123 1082.00 12.68 30P08 012</td></tr>'});
    assert.equal(await h.save(), true);
    assert.match(h.footer.innerHTML, /1082.00/);
    assert.equal(h.rebound[0], h.footer);
    assert.equal(new URLSearchParams(h.calls[0].body).get('field'), 'aircraft');
});
test('clearing the final selection can replace the footer with blank rows', async () => {
    const h = harness({ok: true, edited: false, value: '', aircraft_rows_html: '<tr><td></td></tr>'});
    await h.save();
    assert.equal(h.footer.innerHTML, '<tr><td></td></tr>');
});
test('failed saves and unrelated cell responses leave aircraft rows intact', async () => {
    for (const h of [harness({error: 'No access'}, false), harness({ok: true, value: '123'})]) {
        await h.save();
        assert.equal(h.footer.innerHTML, 'Previous rows');
        assert.equal(h.rebound.length, 0);
    }
});
test('rebinding manual footer editors cannot attach duplicate save handlers', () => {
    const handlers = [];
    const content = {dataset: {}, closest: () => ({}), addEventListener: name => handlers.push(name)};
    const context = {setCellEditedState() {}, saveCell() {}};
    const stop = template.indexOf('    bindWorkingTextCells(document);', end);
    vm.runInNewContext(template.slice(end, stop), context);
    const root = {querySelectorAll: () => [content]};
    context.bindWorkingTextCells(root);
    context.bindWorkingTextCells(root);
    assert.deepEqual(handlers, ['input', 'blur', 'keydown']);
});
