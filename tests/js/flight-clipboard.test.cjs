const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

function element() {
    const listeners = new Map();
    return {
        disabled: false, textContent: '',
        addEventListener: (name, callback) => listeners.set(name, callback),
        fire: (name, event = {}) => listeners.get(name)?.({preventDefault() {}, ...event}),
        closest: () => null,
    };
}

function flight(id = '1', extra = {}) {
    return {dataset: {assignmentId: id, lane: 'flights', codeType: 'event', ...extra}};
}

function harness({stored, storageFails = false} = {}) {
    const document = element();
    const storage = new Map(stored ? [['unit-user', stored]] : []);
    const window = {getSelection: () => ''};
    const context = {
        window, document, URLSearchParams,
        sessionStorage: {
            getItem: key => { if (storageFails) throw Error('Storage blocked'); return storage.get(key) || null; },
            setItem: (key, value) => { if (storageFails) throw Error('Storage blocked'); storage.set(key, value); },
        },
    };
    vm.runInNewContext(fs.readFileSync(path.resolve(__dirname, '../../static/js/flight-clipboard.js'), 'utf8'), context);
    let selected = [flight()];
    let response = {token: 'signed', count: 1, time: '08:00'};
    let failure = false;
    const requests = [];
    const pasted = [];
    const options = {
        copyButton: element(), pasteButton: element(), status: element(),
        storageKey: 'unit-user', date: '2026-10-17', copyUrl: '/copy', pasteUrl: '/paste',
        selectedBlocks: () => selected,
        post: async (url, body) => { requests.push([url, body]); if (failure) throw Error('Offline'); return response; },
        onPaste: data => pasted.push(data),
    };
    const controller = window.FlightClipboard.create(options);
    return {
        options, document, requests, pasted, storage, controller, window,
        pasteDestination: window.FlightClipboard.pasteDestination,
        select: blocks => { selected = blocks; controller.selectionChanged(); },
        response: value => { response = value; },
        fail: value => { failure = value; },
    };
}

test('copy is enabled only for selected flights, not notes, MX or other lanes', () => {
    const h = harness();
    assert.equal(h.options.copyButton.disabled, false);
    assert.equal(h.options.pasteButton.disabled, true);
    for (const selection of [[], [flight('2', {isNotesNode: 'true'})], [flight('2', {codeType: 'mx'})],
        [flight('2', {lane: 'simulator'})], [flight(), flight('2', {externalAgencyId: '9'})]]) {
        h.select(selection);
        assert.equal(h.options.copyButton.disabled, true);
    }
    h.select([flight(), flight('2')]);
    assert.equal(h.options.copyButton.disabled, false);
});

test('copy captures selected IDs and enables paste across page navigation', async () => {
    const h = harness();
    h.select([flight('5'), flight('6')]);
    h.response({token: 'group-token', count: 2, time: '09:30'});
    await h.options.copyButton.fire('click');
    assert.equal(h.requests[0][0], '/copy');
    assert.equal(h.requests[0][1].get('assignment_ids'), '5,6');
    assert.equal(h.options.pasteButton.disabled, false);
    assert.equal(h.options.status.textContent, 'Copied 2 flights.');
    const nextPage = harness({stored: h.storage.get('unit-user')});
    nextPage.options.date = '2026-10-20';
    await nextPage.options.pasteButton.fire('click');
    assert.equal(nextPage.requests[0][1].get('date'), '2026-10-20');
    assert.equal(nextPage.requests[0][1].get('time'), '10:30');
});

test('paste immediately posts one hour later without a dialog and allows repeated pastes', async () => {
    const h = harness();
    await h.options.copyButton.fire('click');
    h.response({items: [{id: 12}]});
    await h.options.pasteButton.fire('click');
    assert.equal(h.requests[1][0], '/paste');
    assert.equal(h.requests[1][1].get('token'), 'signed');
    assert.equal(h.requests[1][1].get('date'), '2026-10-17');
    assert.equal(h.requests[1][1].get('time'), '09:00');
    assert.equal(h.pasted.length, 1);
    assert.equal(h.options.pasteButton.disabled, false);
    await h.options.pasteButton.fire('click');
    assert.equal(h.requests[2][1].get('time'), '09:00');
    assert.equal(h.pasted.length, 2);
});

test('keyboard shortcuts leave text editing and selected browser text alone', async () => {
    const h = harness();
    let prevented = 0;
    const event = {ctrlKey: true, key: 'c', target: element(), preventDefault: () => prevented++};
    await h.document.fire('keydown', {...event, target: {closest: () => ({})}});
    assert.equal(h.requests.length, 0);
    h.window.getSelection = () => 'selected text';
    await h.document.fire('keydown', event);
    assert.equal(h.requests.length, 0);
    h.window.getSelection = () => '';
    await h.document.fire('keydown', event);
    await new Promise(setImmediate);
    assert.equal(h.requests.length, 1);
    assert.equal(prevented, 1);
    h.document.fire('keydown', {...event, key: 'v'});
    await new Promise(setImmediate);
    assert.equal(h.requests[1][0], '/paste');
    assert.equal(h.requests[1][1].get('time'), '09:00');
});

test('copy and paste still work when browser storage is blocked or corrupted', async () => {
    for (const options of [{storageFails: true}, {stored: 'not json'}]) {
        const h = harness(options);
        assert.equal(h.options.pasteButton.disabled, true);
        await h.options.copyButton.fire('click');
        assert.equal(h.options.pasteButton.disabled, false);
        await h.options.pasteButton.fire('click');
        assert.equal(h.requests[1][0], '/paste');
    }
});

test('network failures preserve clipboard and recover controls', async () => {
    const h = harness();
    h.fail(true);
    await h.options.copyButton.fire('click');
    assert.equal(h.options.copyButton.disabled, false);
    assert.equal(h.options.status.textContent, 'Copy failed. Try again.');
    h.fail(false);
    await h.options.copyButton.fire('click');
    h.fail(true);
    await h.options.pasteButton.fire('click');
    assert.equal(h.options.status.textContent, 'Paste failed. Try again.');
    assert.equal(h.options.pasteButton.disabled, false);
    h.fail(false);
    await h.options.pasteButton.fire('click');
    assert.equal(h.pasted.length, 1);
});

test('one hour offset preserves minutes and rolls over midnight, months, years and leap days', () => {
    const h = harness();
    for (const [date, time, expectedDate, expectedTime] of [
        ['2026-10-17', '08:15', '2026-10-17', '09:15'],
        ['2026-10-17', '23:30', '2026-10-18', '00:30'],
        ['2026-12-31', '23:45', '2027-01-01', '00:45'],
        ['2026-02-28', '23:00', '2026-03-01', '00:00'],
        ['2028-02-28', '23:00', '2028-02-29', '00:00'],
        ['2026-03-08', '01:30', '2026-03-08', '02:30'],
    ]) {
        const destination = h.pasteDestination(date, time);
        assert.equal(destination.date, expectedDate);
        assert.equal(destination.time, expectedTime);
    }
});

test('rapid repeated paste clicks cannot submit a second request while saving', async () => {
    const h = harness();
    await h.options.copyButton.fire('click');
    let finish;
    h.response(new Promise(resolve => { finish = resolve; }));
    const first = h.options.pasteButton.fire('click');
    assert.equal(h.options.pasteButton.disabled, true);
    assert.equal(h.options.copyButton.disabled, true);
    await h.options.pasteButton.fire('click');
    assert.equal(h.requests.length, 2);
    finish({items: [{id: 12}]});
    await first;
    assert.equal(h.options.pasteButton.disabled, false);
    assert.equal(h.pasted.length, 1);
});
