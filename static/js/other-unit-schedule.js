(function () {
    'use strict';

    function bind(toolbar, root, fetcher) {
        const toggle = toolbar.querySelector('[data-other-unit-toggle]');
        const refresh = toolbar.querySelector('[data-other-unit-refresh]');
        const status = toolbar.querySelector('[data-other-unit-status]');
        const grids = Array.from(root.querySelectorAll('[data-other-unit-lane]'));
        let active = false;
        let busy = false;
        let lastStamp = '';

        function clear() {
            grids.forEach(grid => { grid.replaceChildren(); grid.hidden = true; });
            active = false;
            toggle.setAttribute('aria-pressed', 'false');
            refresh.hidden = true;
            status.textContent = '';
        }

        async function load() {
            if (busy) return;
            busy = true;
            toggle.disabled = refresh.disabled = true;
            toolbar.setAttribute('aria-busy', 'true');
            status.textContent = 'Loading ' + toolbar.dataset.unit + '...';
            try {
                const url = new URL(toolbar.dataset.url, window.location.href);
                url.searchParams.set('date', toolbar.dataset.date);
                const response = await fetcher(url.toString(), {cache: 'no-store', credentials: 'same-origin'});
                if (!response.ok || response.redirected) throw new Error('Snapshot unavailable');
                const snapshot = await response.json();
                if (snapshot.date !== toolbar.dataset.date || snapshot.unit !== toolbar.dataset.unit || !Array.isArray(snapshot.lanes)) {
                    throw new Error('Invalid snapshot');
                }
                const captured = new Date(snapshot.captured_at);
                if (!Number.isFinite(captured.getTime())) throw new Error('Invalid timestamp');
                grids.forEach(function (grid) {
                    const lane = snapshot.lanes.find(lane => lane.key === grid.dataset.otherUnitLane);
                    const nodes = (lane ? lane.items : []).map(function (item) {
                        const node = document.createElement('article');
                        node.className = 'other-unit-node';
                        node.style.gridColumn = Number(item.start) + ' / span ' + Number(item.span);
                        node.style.gridRow = Number(item.row) + ' / span ' + Number(item.height || 1);
                        if (/^#[0-9a-f]{6}$/i.test(item.color)) node.style.setProperty('--other-unit-color', item.color);
                        node.title = snapshot.unit + ' ' + item.start_time + '-' + item.end_time + '\n' + item.text + '\n' + (item.detail || '');
                        const label = document.createElement('small');
                        label.textContent = snapshot.unit + ' ' + item.start_time + '-' + item.end_time;
                        const text = document.createElement('span');
                        text.textContent = item.text;
                        node.append(label, text);
                        return node;
                    });
                    grid.replaceChildren(...nodes);
                    grid.hidden = nodes.length === 0;
                    grid.setAttribute('aria-label', snapshot.unit + ' plans, read only');
                });
                active = true;
                toggle.setAttribute('aria-pressed', 'true');
                refresh.hidden = false;
                lastStamp = captured.toLocaleTimeString('en-GB', {timeZone: 'Asia/Tokyo', hour12: false});
                const count = snapshot.lanes.reduce((total, lane) => total + lane.items.length, 0);
                status.textContent = lastStamp + ' JST' + (count ? '' : ' - No plans');
                status.title = captured.toLocaleString('en-GB', {timeZone: 'Asia/Tokyo'}) + ' JST';
            } catch (error) {
                status.textContent = active ? 'Refresh failed - showing ' + lastStamp + ' JST' : 'Could not load ' + toolbar.dataset.unit + '. Try again.';
            } finally {
                busy = false;
                toggle.disabled = refresh.disabled = false;
                toolbar.setAttribute('aria-busy', 'false');
            }
        }

        toggle.addEventListener('click', () => { if (!busy) { if (active) clear(); else load(); } });
        refresh.addEventListener('click', load);
    }

    window.OtherUnitSchedule = {bind: bind};
    document.addEventListener('DOMContentLoaded', function () {
        document.querySelectorAll('[data-other-unit-schedule]').forEach(toolbar => bind(toolbar, document, window.fetch.bind(window)));
    });
}());
