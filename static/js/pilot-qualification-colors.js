document.addEventListener('DOMContentLoaded', function () {
    const form = document.querySelector('#pilot-roster-form form');
    if (!form) return;
    const qualification = form.querySelector('[name="qualification"]');
    const color = form.querySelector('[name="color"]');
    if (!qualification || !color) return;

    function updateColor() {
        const selected = qualification.selectedOptions[0];
        const inherited = selected ? selected.dataset.color : '';
        if (inherited) color.value = inherited;
        color.disabled = Boolean(inherited);
    }

    qualification.addEventListener('change', updateColor);
    updateColor();
});
