const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

const template = fs.readFileSync(path.resolve(__dirname, '../../events/templates/events/event_list.html'), 'utf8');
const start = template.indexOf('    function buildAirportSelectHtml(');
const end = template.indexOf('    function buildResizeHandle(', start);
const source = template.slice(start, end).replace(
    /{% for airport in flight_airports %}[\s\S]*?{% endfor %}/,
    "['RJOI', 'RJOI'], ['RJFN', 'RJFN'],"
);
const context = {escapeHtml: value => String(value).replace(/[&<>"']/g, char => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[char]))};
vm.createContext(context);
vm.runInContext(source, context);

test('saved airfields missing from the current roster remain selected', () => {
    const html = context.buildAirportSelectHtml('arrival', 'RODN');
    assert.ok(html.includes('<option value="RODN" selected>RODN</option>'));
    assert.equal((html.match(/ selected/g) || []).length, 1);
});

test('known airfields are not duplicated and clearing remains available', () => {
    const html = context.buildAirportSelectHtml('departure', 'RJOI');
    assert.equal((html.match(/value="RJOI"/g) || []).length, 1);
    assert.ok(context.buildAirportSelectHtml('departure', '').includes('<option value="" selected>DEP</option>'));
});

test('stored airfield values are escaped in option labels and attributes', () => {
    const html = context.buildAirportSelectHtml('arrival', '"><img src=x>');
    assert.ok(html.includes('&quot;&gt;&lt;img src=x&gt;'));
    assert.ok(!html.includes('<img'));
});
