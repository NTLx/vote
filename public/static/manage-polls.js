const pollManagement = document.getElementById("poll-management");
const pollChecks = Array.from(pollManagement.querySelectorAll(".poll-checkbox"));
const selectAll = document.getElementById("poll-select-all");
const selectionCount = document.getElementById("poll-selection-count");
const batchButtons = pollManagement.querySelectorAll("[data-batch]");
const selectionLabels = ["zh", "en"].map(language => {
    const attribute = "data-l10n-text-" + language;
    return [attribute, selectionCount.getAttribute(attribute)];
});

function updatePollSelection() {
    const count = pollChecks.filter(check => check.checked).length;
    selectAll.checked = count === pollChecks.length;
    selectAll.indeterminate = count > 0 && count < pollChecks.length;
    for (const button of batchButtons) button.disabled = !count;
    for (const [attribute, message] of selectionLabels) {
        selectionCount.setAttribute(attribute, message.replace("{count}", count));
    }
    applyLocalizedAttributes(selectionCount, document.documentElement.lang);
}

selectAll.addEventListener("change", () => {
    for (const check of pollChecks) check.checked = selectAll.checked;
    updatePollSelection();
});
for (const check of pollChecks) check.addEventListener("change", updatePollSelection);
document.getElementById("poll-select-all-label").hidden = false;
window.addEventListener("pageshow", updatePollSelection);
updatePollSelection();
