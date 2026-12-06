const splitForm = document.getElementById("split-form");
const loadScope = document.getElementById("load-scope");
const pollSelect = splitForm.elements.poll_id;
const optionSelect = splitForm.elements.option_id;

loadScope.hidden = true;
pollSelect.addEventListener("change", () => {
    if (optionSelect) optionSelect.value = "";
    splitForm.requestSubmit(loadScope);
});
optionSelect?.addEventListener("change", () => splitForm.requestSubmit(loadScope));
