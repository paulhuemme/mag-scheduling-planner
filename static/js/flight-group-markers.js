(function () {
    'use strict';
    const colors = ['#79e5ff', '#d6b3ff', '#a7ec8c', '#ffb5d5', '#ffd078', '#b6caff'];

    function refresh(lane) {
        if (lane && !lane.classList.contains('pilot-lane-grid-flights') && !lane.classList.contains('pilot-lane-grid-airspace')) return;
        const lanes = Array.from(document.querySelectorAll('.pilot-lane-grid-flights, .pilot-lane-grid-airspace'));
        const groups = new Map();
        lanes.forEach(function (grid) {
            grid.querySelectorAll('.flight-group-frame, .flight-group-badge').forEach(node => node.remove());
            grid.querySelectorAll('.pilot-schedule-block').forEach(function (block) {
                block.classList.remove('flight-group-member');
                block.style.removeProperty('--flight-group-color');
                delete block.dataset.flightGroupLabel;
                if (!block.dataset.groupKey || (block.dataset.isNotesNode === 'true' && !grid.classList.contains('pilot-lane-grid-flights')) || block.dataset.externalAgencyId || block.dataset.codeType === 'mx') return;
                if (!groups.has(block.dataset.groupKey)) groups.set(block.dataset.groupKey, []);
                groups.get(block.dataset.groupKey).push({block, grid});
            });
        });
        const visible = Array.from(groups.values()).filter(entries => entries.length > 1 && entries.some(entry => entry.grid.classList.contains('pilot-lane-grid-flights') && entry.block.dataset.isNotesNode !== 'true'));
        visible.sort((left, right) => Math.min(...left.map(entry => Number(entry.block.dataset.assignmentId))) - Math.min(...right.map(entry => Number(entry.block.dataset.assignmentId))));
        visible.forEach(function (entries, index) {
            const color = colors[index % colors.length];
            lanes.forEach(function (grid) {
            const blocks = entries.filter(entry => entry.grid === grid).map(entry => entry.block);
            if (!blocks.length) return;
            let start = Infinity, end = 1, rowStart = Infinity, rowEnd = 1;
            blocks.forEach(function (block) {
                const columns = (block.style.gridColumn || '').match(/(\d+)\s*\/\s*span\s*(\d+)/);
                const rows = (block.style.gridRow || '').match(/(\d+)(?:\s*\/\s*span\s*(\d+))?/);
                if (!columns || !rows) return;
                start = Math.min(start, Number(columns[1]));
                end = Math.max(end, Number(columns[1]) + Number(columns[2]));
                rowStart = Math.min(rowStart, Number(rows[1]));
                rowEnd = Math.max(rowEnd, Number(rows[1]) + Number(rows[2] || 1));
                for (const type of ['brief', 'debrief']) {
                    const extensionStart = Number(block.dataset[type + 'StartIndex'] || 0);
                    const extensionSpan = Number(block.dataset[type + 'Span'] || 0);
                    if (extensionStart && extensionSpan) {
                        start = Math.min(start, extensionStart);
                        end = Math.max(end, extensionStart + extensionSpan);
                    }
                }
                block.classList.add('flight-group-member');
                block.style.setProperty('--flight-group-color', color);
            });
            if (!Number.isFinite(start) || !Number.isFinite(rowStart)) return;
            const frame = document.createElement('div');
            frame.className = 'flight-group-frame';
            frame.dataset.flightGroupKey = blocks[0].dataset.groupKey;
            frame.setAttribute('aria-hidden', 'true');
            frame.style.gridColumn = start + ' / span ' + (end - start);
            frame.style.gridRow = rowStart + ' / span ' + (rowEnd - rowStart);
            frame.style.setProperty('--flight-group-color', color);
            if (blocks[0].dataset.groupDisplay === 'overlay') frame.style.marginBottom = '-' + ((blocks.length - 1) * 3 + 2) + 'px';
            grid.appendChild(frame);
            });
        });
    }

    window.FlightGroupMarkers = {refresh};
    document.addEventListener('DOMContentLoaded', function () {
        refresh();
    });
}());
