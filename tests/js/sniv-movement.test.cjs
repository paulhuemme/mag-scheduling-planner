const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const template = fs.readFileSync('events/templates/events/event_list.html', 'utf8');

test('SNIVs without a code can move within Duties and SNIVs, including ones with pilots', () => {
    const context = {isNotesNode: () => false, isSShopCodeType: () => false, pilotLanes: ['flights', 'simulator']};
    vm.createContext(context);
    vm.runInContext(template.slice(template.indexOf('function canDropInLane('), template.indexOf('function buildExternalStatusSelect(')), context);
    for (const pilotId of ['', '12']) {
        const node = {dataset: {nodeType: 'assignment', lane: 'planned_flow', isSniv: 'true', codeType: '', pilotId}};
        assert.equal(context.canDropInLane(node, 'planned_flow'), true);
        for (const lane of ['flights', 'simulator', 'airspace', 'maintenance', 'meeting']) {
            assert.equal(context.canDropInLane(node, lane), false);
            assert.equal(context.getLaneError(node, lane), 'Duty and SNIV nodes can only go in Duties and Snivs.');
        }
    }
    assert.equal(context.canDropInLane({dataset: {nodeType: 'assignment', lane: 'flights', pilotId: '12'}}, 'planned_flow'), false);
});
