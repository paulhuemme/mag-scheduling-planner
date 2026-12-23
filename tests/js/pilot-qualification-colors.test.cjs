const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

function harness(initialColor = '', pilotColor = '#e60000') {
    const handlers = {};
    const qualification = {
        selectedOptions: [{dataset: {color: initialColor}}],
        addEventListener: (name, callback) => { handlers[name] = callback; },
    };
    const color = {value: pilotColor, disabled: false};
    const form = {querySelector: (selector) => selector === '[name="qualification"]' ? qualification : color};
    const document = {
        querySelector: () => form,
        addEventListener: (_name, callback) => callback(),
    };
    vm.runInNewContext(fs.readFileSync(path.resolve(__dirname, '../../static/js/pilot-qualification-colors.js'), 'utf8'), {document});
    return {
        color,
        select: (value) => {
            qualification.selectedOptions = value === null ? [] : [{dataset: {color: value}}];
            handlers.change();
        },
    };
}

test('selecting a qualification automatically displays and locks its color', () => {
    const h = harness();
    h.select('#35854a');
    assert.equal(h.color.value, '#35854a');
    assert.equal(h.color.disabled, true);
    h.select('#9636ac');
    assert.equal(h.color.value, '#9636ac');
});

test('editing a pilot initially displays the selected qualification color', () => {
    const h = harness('#35854a', '#123456');
    assert.equal(h.color.value, '#35854a');
    assert.equal(h.color.disabled, true);
});

test('no qualification or legacy uncolored qualifications allow manual colors', () => {
    const h = harness('', '#123456');
    assert.equal(h.color.value, '#123456');
    assert.equal(h.color.disabled, false);
    h.select('#35854a');
    h.select('');
    assert.equal(h.color.disabled, false);
    h.select(null);
    assert.equal(h.color.disabled, false);
});
