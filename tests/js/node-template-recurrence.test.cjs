const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

const script = fs.readFileSync(path.resolve(__dirname, '../../static/js/node-template-recurrence.js'), 'utf8');

function harness() {
    const names = ['repeat', 'repeat_start_date', 'repeat_until_date', 'repeat_weekday', 'repeat_monthly_pattern',
        'repeat_day_of_month', 'repeat_monthly_week', 'repeat_monthly_weekday', 'repeat_start_time', 'repeat_end_time'];
    const controls = Object.fromEntries(names.map(name => {
        const row = {hidden: false, style: {setProperty() {}, removeProperty() {}}};
        const field = {dataset: {nodeRecurrence: name}, value: name === 'repeat_monthly_pattern' ? 'date' : '',
            disabled: false, row, handlers: {}, closest: () => row,
            addEventListener(event, handler) {this.handlers[event] = handler;}};
        return [name, field];
    }));
    controls.repeat.value = 'none';
    const form = {
        querySelector(selector) {return selector.includes('repeat_monthly_pattern') ? controls.repeat_monthly_pattern : controls.repeat;},
        querySelectorAll(selector) {return selector === '[data-node-recurrence]' ? Object.values(controls) : [];},
    };
    const context = {window: {}, document: {addEventListener() {}}};
    vm.runInNewContext(script, context);
    context.window.NodeTemplateRecurrence.bind(form);
    return {controls, change(value) {controls.repeat.value = value; controls.repeat.handlers.change();}};
}

test('nonrecurring templates hide and disable all date and time settings', () => {
    const h = harness();
    for (const [name, field] of Object.entries(h.controls)) {
        if (name !== 'repeat') {
            assert.equal(field.row.hidden, true);
            assert.equal(field.disabled, true);
        }
    }
});

test('daily shows only date bounds and times; weekly also shows its weekday', () => {
    const h = harness();
    h.change('daily');
    assert.equal(h.controls.repeat_start_date.row.hidden, false);
    assert.equal(h.controls.repeat_start_time.row.hidden, false);
    assert.equal(h.controls.repeat_weekday.row.hidden, true);
    h.change('weekly');
    assert.equal(h.controls.repeat_weekday.row.hidden, false);
    assert.equal(h.controls.repeat_monthly_pattern.row.hidden, true);
});

test('monthly switches between a calendar date and an ordinal weekday pattern', () => {
    const h = harness();
    h.change('monthly');
    assert.equal(h.controls.repeat_day_of_month.row.hidden, false);
    assert.equal(h.controls.repeat_monthly_week.row.hidden, true);
    h.controls.repeat_monthly_pattern.value = 'weekday';
    h.controls.repeat_monthly_pattern.handlers.change();
    assert.equal(h.controls.repeat_day_of_month.row.hidden, true);
    assert.equal(h.controls.repeat_monthly_week.row.hidden, false);
    assert.equal(h.controls.repeat_monthly_weekday.row.hidden, false);
});

test('turning recurrence off disables old choices but keeps their values for editing', () => {
    const h = harness();
    h.change('weekly');
    h.controls.repeat_weekday.value = '3';
    h.change('none');
    assert.equal(h.controls.repeat_weekday.disabled, true);
    assert.equal(h.controls.repeat_weekday.value, '3');
    h.change('weekly');
    assert.equal(h.controls.repeat_weekday.disabled, false);
    assert.equal(h.controls.repeat_weekday.value, '3');
});
