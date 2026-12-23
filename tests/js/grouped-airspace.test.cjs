const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const template = fs.readFileSync('events/templates/events/event_list.html', 'utf8');
const block = (lane, codeType, extra = {}) => ({dataset: {lane, codeType, ...extra}});
const isFlight = node => node.dataset.lane === 'flights' && !node.dataset.externalAgencyId && node.dataset.isNotesNode !== 'true' && (!node.dataset.codeType || node.dataset.codeType === 'event');

test('the Group action accepts flight and airspace selection across rows and ungrouping from airspace', () => {
    const context = {pilotLanes: ['flights', 'simulator'], window: {FlightClipboard: {isFlight}}};
    vm.createContext(context);
    vm.runInContext(template.slice(template.indexOf('function getSelectedFlightSimLane('), template.indexOf('function setScheduleActionStatus(')), context);
    const lane = nodes => context.getSelectedFlightSimLane(nodes);
    assert.equal(lane([block('flights', 'event'), block('airspace', 'airspace')]), 'flights');
    assert.equal(lane([block('airspace', 'airspace', {groupKey: 'linked'})]), 'flights');
    assert.equal(lane([block('simulator', 'simulator'), block('airspace', 'airspace')]), '');
    assert.equal(lane([block('flights', 'event', {isNotesNode: 'true'}), block('airspace', 'airspace')]), '');
    assert.equal(lane([block('airspace', 'airspace')]), '');
});

test('airspace resize affects its own window while flight resize still includes flight peers', () => {
    const flight = block('flights', 'event'), wing = block('flights', 'event');
    const area = block('airspace', 'airspace'), otherArea = block('airspace', 'airspace');
    const context = {getGroupedScheduleBlocks: () => [flight, wing, area, otherArea], canSlideScheduleBlock: () => true};
    vm.createContext(context);
    vm.runInContext(template.slice(template.indexOf('function getResizableScheduleBlocks('), template.indexOf('function startScheduleResize(')), context);
    assert.deepEqual(Array.from(context.getResizableScheduleBlocks(area)), [area]);
    assert.deepEqual(Array.from(context.getResizableScheduleBlocks(flight)), [flight, wing]);
});

test('flight notes can join flight groups and resize independently without admitting simulator notes', () => {
    const context = {pilotLanes: ['flights', 'simulator'], window: {FlightClipboard: {isFlight}}};
    vm.createContext(context);
    vm.runInContext(template.slice(template.indexOf('function getSelectedFlightSimLane('), template.indexOf('function setScheduleActionStatus(')), context);
    const flight = block('flights', 'event');
    const note = block('flights', '', {isNotesNode: 'true'});
    assert.equal(context.getSelectedFlightSimLane([flight, note]), 'flights');
    assert.equal(context.getSelectedFlightSimLane([note]), '');
    note.dataset.groupKey = 'linked';
    assert.equal(context.getSelectedFlightSimLane([note]), 'flights');
    assert.equal(context.getSelectedFlightSimLane([flight, block('simulator', '', {isNotesNode: 'true'})]), '');
    const sizing = {getGroupedScheduleBlocks: () => [flight, note], canSlideScheduleBlock: () => true};
    vm.createContext(sizing);
    vm.runInContext(template.slice(template.indexOf('function getResizableScheduleBlocks('), template.indexOf('function startScheduleResize(')), sizing);
    assert.deepEqual(Array.from(sizing.getResizableScheduleBlocks(flight)), [flight]);
    assert.deepEqual(Array.from(sizing.getResizableScheduleBlocks(note)), [note]);
});
