const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

const template = fs.readFileSync(path.resolve(__dirname, '../../events/templates/events/event_list.html'), 'utf8');
function sourceBetween(start, end) {
    const index = template.indexOf(start);
    assert.notEqual(index, -1);
    return template.slice(index, template.indexOf(end, index));
}
const context = {
    eventCodes: [['', 'Code'], ['1', '2201'], ['2', '10'], ['3', '2']],
    escapeHtml: value => String(value).replace(/[&<>"']/g, char => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[char])),
};
vm.createContext(context);
vm.runInContext(sourceBetween('    function getFlightCodeOptions(', '    function buildCodeSelectHtml('), context);

test('flight checkboxes sort numerically and keep multiple selections', () => {
    const html = context.buildFlightCodeControlsHtml({dataset: {codeIds: '1,3'}});
    assert.ok(html.indexOf('>2</span>') < html.indexOf('>10</span>'));
    assert.ok(html.indexOf('>10</span>') < html.indexOf('>2201</span>'));
    assert.equal((html.match(/ checked/g) || []).length, 2);
    assert.ok(!html.includes('value=""'));
    assert.ok(html.includes('<details class="pilot-detail-flight-code-dropdown"><summary'));
    assert.ok(html.includes('aria-label="Flight Codes: 2, 2201"'));
    assert.ok(!/<details[^>]*\bopen\b/.test(html));
    assert.ok(html.includes('aria-label="Search flight codes"'));
});

function dropdownHarness() {
    const rows = ['2', '10', '2201'].map(text => {
        const input = {checked: text === '2201', handlers: {}, addEventListener(name, callback) { this.handlers[name] = callback; }};
        return {textContent: text, hidden: false, input, querySelector: () => input};
    });
    const span = {textContent: '2201'};
    const summary = {
        title: '2201', attributes: {}, querySelector: () => span,
        setAttribute(name, value) { this.attributes[name] = value; }, focus() { this.focused = true; },
    };
    const search = {value: '', handlers: {}, addEventListener(name, callback) { this.handlers[name] = callback; }};
    const dropdown = {
        open: true, handlers: {}, addEventListener(name, callback) { this.handlers[name] = callback; },
        querySelector: selector => selector === 'summary' ? summary : search,
        querySelectorAll: () => rows,
    };
    context.bindFlightCodeDropdown({querySelector: () => dropdown});
    return {rows, span, summary, search, dropdown};
}

test('selection updates the collapsed summary without closing the dropdown', () => {
    const h = dropdownHarness();
    h.rows[0].input.checked = true;
    h.rows[0].input.handlers.change();
    assert.equal(h.span.textContent, '2, 2201');
    assert.equal(h.summary.title, '2, 2201');
    assert.equal(h.summary.attributes['aria-label'], 'Flight Codes: 2, 2201');
    assert.equal(h.dropdown.open, true);
    h.rows.forEach(row => { row.input.checked = false; });
    h.rows[0].input.handlers.change();
    assert.equal(h.span.textContent, 'Select codes');
});

test('search filters a long list without clearing checked codes', () => {
    const h = dropdownHarness();
    h.search.value = ' 10 ';
    h.search.handlers.input();
    assert.deepEqual(h.rows.map(row => row.hidden), [true, false, true]);
    assert.equal(h.rows[2].input.checked, true);
    h.dropdown.open = false;
    h.dropdown.handlers.toggle();
    assert.equal(h.search.value, '');
    assert.deepEqual(h.rows.map(row => row.hidden), [false, false, false]);
    assert.equal(h.rows[2].input.checked, true);
});

test('Escape closes the menu and returns focus to its summary', () => {
    const h = dropdownHarness();
    h.dropdown.handlers.keydown({key: 'Escape'});
    assert.equal(h.dropdown.open, false);
    assert.equal(h.summary.focused, true);
});

test('existing inactive codes remain available without duplicating active ones', () => {
    const html = context.buildFlightCodeControlsHtml({dataset: {
        codeIds: '1,4', flightCodes: JSON.stringify([['1', '2201'], ['4', '5']]),
    }});
    assert.ok(html.includes('value="4" checked'));
    assert.equal((html.match(/value="1"/g) || []).length, 1);
    assert.ok(html.indexOf('>2</span>') < html.indexOf('>5</span>'));
});

test('legacy primary codes, malformed stored data and unsafe labels are handled', () => {
    const html = context.buildFlightCodeControlsHtml({dataset: {
        codeId: '1', flightCodes: 'invalid json',
    }});
    assert.ok(html.includes('value="1" checked'));
    const escaped = context.buildFlightCodeControlsHtml({dataset: {flightCodes: JSON.stringify([['4', '<img src=x>']])}});
    assert.ok(escaped.includes('&lt;img src=x&gt;'));
    assert.ok(!escaped.includes('<img'));
});

test('autosave captures all checked codes and can explicitly clear every code', () => {
    const makeInput = (value, checked) => ({value, checked, matches: selector => selector === '.pilot-detail-flight-code'});
    const saveContext = {
        URLSearchParams, block: {dataset: {assignmentId: '100', lane: 'flights'}}, isNoteNode: false,
        editorInput: () => null, editorInputs: [makeInput('3', true), makeInput('2', false), makeInput('1', true)],
    };
    vm.createContext(saveContext);
    vm.runInContext(sourceBetween('        function buildNodeApplyBody()', '        async function submitNodeChanges('), saveContext);
    assert.equal(saveContext.buildNodeApplyBody().get('code_ids'), '3,1');
    saveContext.editorInputs.forEach(input => { input.checked = false; });
    assert.equal(saveContext.buildNodeApplyBody().get('code_ids'), '');
    assert.equal(saveContext.buildNodeApplyBody().has('code_id'), false);
});
