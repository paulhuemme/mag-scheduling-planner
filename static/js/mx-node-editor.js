(function () {
    const editor = document.querySelector('[data-mx-node-editor]');
    if (!editor) return;
    const status = editor.querySelector('[data-mx-editor-status]');
    const csrf = editor.querySelector('[name="csrfmiddlewaretoken"]').value;
    let selected = null;
    let resizing = null;
    let saving = false;
    let suppressClick = false;

    async function save(values) {
        if (saving) return;
        saving = true;
        editor.querySelector('button[type="submit"]').disabled = true;
        status.textContent = 'Saving...';
        try {
            const response = await fetch(editor.dataset.updateUrl, {
                method: 'POST',
                headers: {'Content-Type': 'application/x-www-form-urlencoded', 'X-CSRFToken': csrf},
                body: new URLSearchParams(values),
            });
            const data = await response.json();
            if (!response.ok) throw new Error(data.error || 'Unable to update the MX action.');
            window.location.reload();
        } catch (error) {
            status.textContent = error.message;
            saving = false;
            editor.querySelector('button[type="submit"]').disabled = false;
        }
    }

    function select(node, scrollToEditor = true) {
        if (saving || !node) return;
        document.querySelectorAll('.mx-month-node-selected').forEach(item => item.classList.remove('mx-month-node-selected'));
        selected = node;
        node.classList.add('mx-month-node-selected');
        editor.hidden = false;
        const values = {
            node_id: node.dataset.nodeId, plan_date: node.dataset.planDate,
            end_date: node.dataset.endDate, start_time: node.dataset.startTime,
            end_time: node.dataset.endTime, notes: node.dataset.notes || '',
        };
        Object.entries(values).forEach(([key, value]) => {editor.elements[key].value = value || '';});
        editor.elements.end_date.min = values.plan_date;
        editor.querySelector('[data-mx-editor-title]').textContent = node.dataset.title || 'MX Node';
        editor.querySelectorAll('[data-mx-range-field]').forEach(label => {
            const readiness = node.dataset.readinessNode === 'true';
            label.hidden = readiness;
            label.querySelector('input').disabled = readiness;
        });
        status.textContent = '';
        if (scrollToEditor && node.classList.contains('mx-month-node') && window.matchMedia('(max-width: 991px)').matches) {
            editor.scrollIntoView({behavior: 'smooth', block: 'center'});
        }
    }

    document.addEventListener('click', event => {
        if (suppressClick) {suppressClick = false; event.preventDefault(); return;}
        const node = event.target.closest('.mx-month-node[data-node-id], .mx-plan-node[data-node-id]');
        if (!node || event.target.closest('button')) return;
        event.preventDefault();
        select(node);
    });
    window.addEventListener('mx-node-selected', event => select(event.detail));
    editor.addEventListener('submit', event => {
        event.preventDefault();
        if (editor.reportValidity()) save(Object.fromEntries(new FormData(editor)));
    });
    editor.elements.plan_date.addEventListener('change', () => {
        editor.elements.end_date.min = editor.elements.plan_date.value;
    });

    document.addEventListener('pointerdown', event => {
        const handle = event.target.closest('.mx-month-node-resize');
        if (!handle || event.button !== 0 || saving) return;
        const node = handle.closest('.mx-month-node');
        event.preventDefault();
        event.stopPropagation();
        select(node, false);
        resizing = {node, endDate: node.dataset.endDate, pointer: event.pointerId};
        node.draggable = false;
        handle.setPointerCapture(event.pointerId);
        document.body.classList.add('mx-month-resize-active');
    });
    document.addEventListener('pointermove', event => {
        if (!resizing || event.pointerId !== resizing.pointer) return;
        const day = document.elementFromPoint(event.clientX, event.clientY)?.closest('.mx-month-day');
        if (!day || day.dataset.planDate < resizing.node.dataset.planDate) return;
        resizing.endDate = day.dataset.planDate;
        editor.elements.end_date.value = resizing.endDate;
        document.querySelectorAll('.mx-month-day-drop-target').forEach(item => item.classList.remove('mx-month-day-drop-target'));
        day.classList.add('mx-month-day-drop-target');
    });
    function finish(event) {
        if (!resizing || event.pointerId !== resizing.pointer) return;
        const state = resizing;
        resizing = null;
        state.node.draggable = true;
        document.body.classList.remove('mx-month-resize-active');
        document.querySelectorAll('.mx-month-day-drop-target').forEach(item => item.classList.remove('mx-month-day-drop-target'));
        if (event.type === 'pointercancel') {select(state.node); return;}
        suppressClick = true;
        if (state.endDate !== state.node.dataset.endDate) {
            save({node_id: state.node.dataset.nodeId, end_date: state.endDate});
        }
    }
    document.addEventListener('pointerup', finish);
    document.addEventListener('pointercancel', finish);
})();
