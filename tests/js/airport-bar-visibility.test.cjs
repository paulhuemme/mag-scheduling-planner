const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');
const vm = require('node:vm');

const template = fs.readFileSync(path.resolve(__dirname, '../../events/templates/events/event_list.html'), 'utf8');
const start = template.indexOf('    function applyScheduleLiveUpdates(');
const end = template.indexOf('    function getWeatherIconHtml(', start);

function harness() {
    function element() {
        return {
            children: [], hidden: false, style: {},
            set innerHTML(value) { this.children = []; this.html = value; },
            appendChild(child) { this.children.push(child); },
        };
    }
    const context = {
        pilotSunLine: element(), pilotHourlyWeatherLine: element(),
        document: {createElement: () => element()}, scheduleTimelineCount: 76,
        escapeHtml: String, getWeatherIconHtml: () => '<i></i>',
    };
    vm.createContext(context);
    vm.runInContext(template.slice(start, end), context);
    return context;
}

const populated = {
    sun_events: [{icao: 'RJOI', sunrise: '0600', sunrise_index: 5, sunset: '1800', sunset_index: 53}],
    flight_weather_rows: [{icao: 'RJOI', hours: [{index: 5, time: '0600', icon: 'sun'}]}],
};

test('empty live updates hide both bars without inserting placeholder content', () => {
    const h = harness();
    h.applyScheduleLiveUpdates({sun_events: [], flight_weather_rows: []});
    for (const bar of [h.pilotSunLine, h.pilotHourlyWeatherLine]) {
        assert.equal(bar.hidden, true);
        assert.equal(bar.children.length, 0);
    }
});

test('locations reveal the bars and clearing the last location hides them again', () => {
    const h = harness();
    h.applyScheduleLiveUpdates(populated);
    assert.equal(h.pilotSunLine.hidden, false);
    assert.equal(h.pilotSunLine.children.length, 2);
    assert.equal(h.pilotHourlyWeatherLine.hidden, false);
    assert.equal(h.pilotHourlyWeatherLine.children.length, 1);
    h.applyScheduleLiveUpdates({sun_events: [], flight_weather_rows: []});
    assert.equal(h.pilotSunLine.hidden, true);
    assert.equal(h.pilotHourlyWeatherLine.hidden, true);
});

test('unrelated node updates do not disturb existing location bars', () => {
    const h = harness();
    h.applyScheduleLiveUpdates(populated);
    h.applyScheduleLiveUpdates({item: {id: 1}});
    assert.equal(h.pilotSunLine.children.length, 2);
    assert.equal(h.pilotHourlyWeatherLine.children.length, 1);
    assert.equal(h.pilotSunLine.hidden, false);
    assert.equal(h.pilotHourlyWeatherLine.hidden, false);
});
