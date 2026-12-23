const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const source = fs.readFileSync('static/js/flight-group-markers.js', 'utf8');

function element(className = '') {
    const node = {className, children: [], dataset: {}, attributes: {},
        style: {setProperty(key, value) {this[key] = value;}, removeProperty(key) {delete this[key];}},
        appendChild(child) {child.parent = this; this.children.push(child);},
        remove() {this.parent.children = this.parent.children.filter(child => child !== this);},
        setAttribute(key, value) {this.attributes[key] = value;},
        querySelectorAll(selector) {
            const matches = selector.split(',').map(value => value.trim().slice(1));
            const found = [];
            function visit(parent) {parent.children.forEach(child => {
                if (matches.some(name => child.className.split(' ').includes(name))) found.push(child);
                visit(child);
            });}
            visit(this);
            return found;
        }};
    node.classList = {contains: name => node.className.split(' ').includes(name),
        add(name) {if (!this.contains(name)) node.className += ' ' + name;},
        remove(name) {node.className = node.className.split(' ').filter(value => value !== name).join(' ');}};
    return node;
}
function flight(id, key, row, extra = {}) {
    const node = element('pilot-schedule-block');
    node.dataset = {assignmentId: String(id), groupKey: key, pilotName: 'Pilot ' + id, ...extra};
    node.style.gridColumn = '13 / span 8';
    node.style.gridRow = row + ' / span 1';
    return node;
}
function harness(blocks) {
    const lane = element('pilot-lane-grid-flights');
    const lanes = [lane];
    blocks.forEach(block => lane.appendChild(block));
    let loaded;
    const context = {window: {}, document: {createElement: () => element(),
        addEventListener: (event, callback) => {loaded = callback;}, querySelectorAll: () => lanes}};
    vm.runInNewContext(source, context);
    return {lane, lanes, addAirspace: blocks => {
        const grid = element('pilot-lane-grid-airspace');
        blocks.forEach(block => grid.appendChild(block));
        lanes.push(grid);
        return grid;
    }, refresh: () => context.window.FlightGroupMarkers.refresh(lane), loaded: () => loaded(),
        frames: () => lane.querySelectorAll('.flight-group-frame'), badges: () => lane.querySelectorAll('.flight-group-badge')};
}

test('one shared outline includes all flights and their brief/debrief periods without moving pilots', () => {
    const blocks = [flight(8, 'alpha', 1, {briefStartIndex: '7', briefSpan: '6'}), flight(9, 'alpha', 2),
        flight(10, 'alpha', 3, {debriefStartIndex: '21', debriefSpan: '2'})];
    const h = harness(blocks);
    h.refresh();
    assert.equal(h.frames().length, 1);
    assert.equal(h.frames()[0].style.gridColumn, '7 / span 16');
    assert.equal(h.frames()[0].style.gridRow, '1 / span 3');
    assert.equal(h.badges().length, 0);
    assert.deepEqual(blocks.map(node => node.dataset.pilotName), ['Pilot 8', 'Pilot 9', 'Pilot 10']);
    assert.deepEqual(blocks.map(node => node.style.gridRow), ['1 / span 1', '2 / span 1', '3 / span 1']);
});

test('airspace and a single flight share outline colors across their own schedule rows without labels', () => {
    const flightNode = flight(8, 'linked', 2);
    const airspace = flight(3, 'linked', 1, {codeType: 'airspace'});
    airspace.style.gridColumn = '9 / span 20';
    const h = harness([flightNode]);
    const airspaceLane = h.addAirspace([airspace]);
    h.loaded();
    const frame = airspaceLane.querySelectorAll('.flight-group-frame')[0];
    assert.equal(h.frames().length, 1);
    assert.equal(frame.style['--flight-group-color'], h.frames()[0].style['--flight-group-color']);
    assert.equal(frame.style.gridColumn, '9 / span 20');
    assert.equal(h.frames()[0].style.gridColumn, '13 / span 8');
    assert.equal(airspaceLane.querySelectorAll('.flight-group-badge').length, 0);
    airspace.dataset.groupKey = '';
    h.refresh();
    assert.equal(h.frames().length, 0);
    assert.equal(airspaceLane.querySelectorAll('.flight-group-frame').length, 0);
});

test('separate groups keep different outline colors without labels and include linked flight notes', () => {
    const blocks = [flight(20, 'beta', 4), flight(21, 'beta', 5), flight(8, 'alpha', 1), flight(9, 'alpha', 2),
        flight(30, 'solo', 6), flight(31, 'solo', 7, {isNotesNode: 'true'})];
    const h = harness(blocks);
    h.refresh();
    assert.equal(h.frames().length, 3);
    assert.equal(h.badges().length, 0);
    assert.ok(blocks.every(node => node.dataset.flightGroupLabel === undefined));
    assert.notEqual(blocks[0].style['--flight-group-color'], blocks[2].style['--flight-group-color']);
    assert.equal(blocks[4].dataset.flightGroupLabel, undefined);
    assert.equal(blocks[5].dataset.flightGroupLabel, undefined);
    assert.equal(blocks[5].classList.contains('flight-group-member'), true);
    assert.equal(blocks[5].style['--flight-group-color'], blocks[4].style['--flight-group-color']);
});

test('updates follow moving or resizing groups and remove markers immediately after ungrouping', () => {
    const blocks = [flight(1, 'alpha', 1), flight(2, 'alpha', 2)];
    const h = harness(blocks);
    h.refresh();
    blocks[1].style.gridColumn = '17 / span 12';
    h.refresh();
    assert.equal(h.frames().length, 1);
    assert.equal(h.badges().length, 0);
    assert.equal(h.frames()[0].style.gridColumn, '13 / span 16');
    blocks[1].dataset.groupKey = '';
    h.refresh();
    assert.equal(h.frames().length, 0);
    assert.equal(h.badges().length, 0);
    assert.equal(blocks[0].classList.contains('flight-group-member'), false);
});

test('initial read-only rendering supports overlaid groups and leaves other lanes alone', () => {
    const h = harness([flight(1, 'alpha', 1, {groupDisplay: 'overlay'}), flight(2, 'alpha', 1, {groupDisplay: 'overlay'})]);
    h.loaded();
    assert.equal(h.frames()[0].style.gridRow, '1 / span 1');
    assert.equal(h.frames()[0].style.marginBottom, '-5px');
    h.lane.className = 'pilot-lane-grid-maintenance';
    h.refresh();
    assert.equal(h.frames().length, 1);
});
