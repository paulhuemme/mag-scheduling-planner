(() => {
    'use strict';
    const button = document.getElementById('currencyAddRequirement');
    const total = document.getElementById('id_requirements-TOTAL_FORMS');
    const template = document.getElementById('currencyRequirementTemplate');
    const list = document.getElementById('currencyRequirements');
    if (!button || !total || !template || !list) return;
    button.addEventListener('click', () => {
        const index = Number(total.value);
        if (index >= 20) return;
        const holder = document.createElement('template');
        holder.innerHTML = template.innerHTML.replaceAll('__prefix__', String(index));
        list.appendChild(holder.content.cloneNode(true));
        total.value = String(index + 1);
        if (index + 1 >= 20) button.disabled = true;
    });
})();
