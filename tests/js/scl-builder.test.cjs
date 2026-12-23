const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const test = require('node:test');
const source = fs.readFileSync(path.resolve(__dirname, '../../static/js/scl-builder.js'), 'utf8');

function harness(value = '', start = value.length, end = start) {
    const code = {value, selectionStart: start, selectionEnd: end, maxLength: 120,
        focus() {}, dispatchEvent() {}, setSelectionRange(a, b) {this.selectionStart = a; this.selectionEnd = b;}};
    const select = {value: '', addEventListener(name, handler) {this.handler = handler;}};
    const context = {window: {}, Event: function () {}, document: {addEventListener() {}}};
    vm.runInNewContext(source, context);
    context.window.SCLBuilder.bind({querySelector: () => code, querySelectorAll: () => [select]});
    return {code, select, insert(value) {select.value = value; select.handler();}};
}
test('letter and number dropdowns insert at the caret without changing typed punctuation', () => {
    const h = harness('P/'); h.insert('Q');
    assert.equal(h.code.value, 'P/Q');
    h.insert('24');
    assert.equal(h.code.value, 'P/Q24');
    assert.equal(h.select.value, '');
});
test('insertion replaces selected text and preserves case and spacing', () => {
    const h = harness('p / Z-01', 4, 5); h.insert('Q');
    assert.equal(h.code.value, 'p / Q-01');
    assert.equal(h.code.selectionStart, 5);
});
test('empty selections do nothing and length limits preserve the existing code', () => {
    const h = harness('A'.repeat(120)); h.insert(''); h.insert('B');
    assert.equal(h.code.value, 'A'.repeat(120));
    assert.equal(h.select.value, '');
});

