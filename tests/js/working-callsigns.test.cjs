const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

const template = fs.readFileSync(path.resolve(__dirname, '../../events/templates/events/working_flight_schedule.html'), 'utf8');
const start = template.indexOf('    function updateRelatedCells(');
const end = template.indexOf('    async function saveCell(', start);
const context = {
    normalizeCellText: value => String(value || '').trim(),
    setCellEditedState: cell => { cell.edited = cell.innerText.trim() !== cell.dataset.originalValue.trim(); },
};
vm.createContext(context);
vm.runInContext(template.slice(start, end), context);

function rowWithCallsign(current = 'Profane 11') {
    function cell(field, originalValue, value) {
        const content = {innerText: value};
        return {dataset: {field, originalValue}, content, querySelector: () => content,
            get innerText() {return content.innerText;}};
    }
    const callsign = cell('callsign', 'Profane 11', current);
    const tr = cell('tr', '2201', '2201');
    return {callsign, tr, event: {closest: () => ({querySelectorAll: () => [callsign, tr]})}};
}

test('editing an event updates its generated callsign without touching flight codes', () => {
    const row = rowWithCallsign();
    context.updateRelatedCells(row.event, {callsign: {value: 'Profane 21', original_value: 'Profane 21'}});
    assert.equal(row.callsign.innerText, 'Profane 21');
    assert.equal(row.callsign.dataset.originalValue, 'Profane 21');
    assert.equal(row.callsign.edited, false);
    assert.equal(row.tr.innerText, '2201');
});

test('a pending callsign edit is not overwritten by an event save response', () => {
    const row = rowWithCallsign('Custom 41');
    context.updateRelatedCells(row.event, {callsign: {value: 'Profane 21', original_value: 'Profane 21'}});
    assert.equal(row.callsign.innerText, 'Custom 41');
    assert.equal(row.callsign.edited, true);
});

test('other cell saves and absent related cells are harmless', () => {
    const row = rowWithCallsign();
    context.updateRelatedCells(row.event);
    context.updateRelatedCells(row.event, {missing: {value: 'value'}});
    assert.equal(row.callsign.innerText, 'Profane 11');
});
