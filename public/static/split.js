const splitForm = document.getElementById("split-form");
const pollSelect = splitForm.querySelector('[name="poll_id"]');
const optionSelect = splitForm.querySelector('[name="option_id"]');
const totalInput = splitForm.querySelector('[name="total"]');
const defaultWeight = splitForm.querySelector('[name="default_weight"]');
const scope = document.getElementById("split-scope");
const loading = document.getElementById("split-loading");
const weights = splitForm.querySelector(".split-weights");
const weightList = document.getElementById("participant-weights");
const weightTemplate = document.getElementById("participant-weight");
const calculate = document.getElementById("calculate-split");
const result = document.getElementById("split-results");
const resultList = result.querySelector(".split-results");
const prompt = document.getElementById("split-prompt");
const empty = document.getElementById("split-empty");
const exportText = document.getElementById("aa-copy-text");
const exportStatus = document.getElementById("copy-status");
const errors = splitForm.querySelectorAll("[data-split-error]");

let roster = null;
let rosterRequest;
let names = [];
const overrides = new Map();

function localizedNumber(element, parameter) {
    const messages = ["zh", "en"].map(language => [language, element.getAttribute(`data-l10n-text-${language}`)]);
    return value => {
        for (const [language, message] of messages) {
            element.setAttribute(`data-l10n-text-${language}`, message.replace(`{${parameter}}`, value));
        }
        applyLocalizedAttributes(element, document.documentElement.lang);
    };
}

const displayCount = localizedNumber(document.getElementById("split-count"), "count");
const displayRoundedTotal = localizedNumber(document.getElementById("rounded-total"), "amount");

function showError(kind) {
    for (const error of errors) error.hidden = error.dataset.splitError !== kind;
}

function clearResult() {
    result.hidden = true;
    prompt.hidden = Boolean(roster && !names.length);
    empty.hidden = !prompt.hidden;
    resultList.replaceChildren();
    exportText.value = "";
    exportText.hidden = true;
    exportStatus.textContent = "";
    exportStatus.removeAttribute("data-l10n-text-zh");
    exportStatus.removeAttribute("data-l10n-text-en");
    showError();
}

function showParticipants() {
    const selectedOption = optionSelect.value;
    names = [...new Set((roster?.votes ?? [])
        .filter(vote => !selectedOption || vote.option_id === selectedOption)
        .map(vote => vote.nickname))];
    scope.hidden = !roster;
    weights.hidden = !names.length;
    calculate.disabled = !names.length;
    displayCount(names.length);

    weightList.replaceChildren(...names.map(nickname => {
        const row = weightTemplate.content.firstElementChild.cloneNode(true);
        const input = row.querySelector("input");
        row.querySelector("span").textContent = nickname;
        input.value = overrides.get(nickname) ?? "";
        applyLocalizedAttributes(input, document.documentElement.lang);
        input.addEventListener("input", () => overrides.set(nickname, input.value));
        return row;
    }));
    clearResult();
}

async function loadPoll() {
    rosterRequest?.abort();
    rosterRequest = new AbortController();
    const {signal} = rosterRequest;
    roster = null;
    overrides.clear();
    optionSelect.length = 1;
    showParticipants();

    const source = pollSelect.selectedOptions[0]?.dataset.url;
    loading.hidden = !source;
    if (!source) return;
    try {
        const response = await fetch(source, {signal});
        if (!response.ok) throw new Error("Could not load poll");
        const data = await response.json();
        if (signal.aborted) return;
        roster = data;
        for (const item of roster.options) optionSelect.add(new Option(item.label, item.id));
        showParticipants();
    } catch {
        if (!signal.aborted) showError("load");
    } finally {
        if (!signal.aborted) loading.hidden = true;
    }
}

function weightUnits(value) {
    if (!/^[0-9]{1,12}(?:\.[0-9]{1,2})?$/.test(value)) return null;
    const [whole, fraction = ""] = value.split(".");
    return BigInt(whole) * 100n + BigInt(fraction.padEnd(2, "0"));
}

function calculateSplit() {
    clearResult();
    if (!names.length) return;
    const total = totalInput.value.trim();
    if (!/^[0-9]{1,18}$/.test(total)) {
        showError("total");
        return;
    }
    const defaultUnits = weightUnits(defaultWeight.value.trim() || "1");
    const units = names.map(nickname => {
        const override = overrides.get(nickname)?.trim();
        return override ? weightUnits(override) : defaultUnits;
    });
    if (defaultUnits === null || units.includes(null)) {
        showError("weight");
        return;
    }
    const sum = units.reduce((acc, value) => acc + value, 0n);
    if (!sum) {
        showError("zero");
        return;
    }

    const shares = units.map(value => (BigInt(total) * value + sum - 1n) / sum);
    names.forEach((nickname, index) => {
        const row = document.createElement("li");
        row.className = "split-row";
        const name = document.createElement("span");
        const amount = document.createElement("strong");
        name.textContent = nickname;
        amount.textContent = shares[index];
        row.append(name, amount);
        resultList.append(row);
    });
    exportText.value = names.map((nickname, index) => `${nickname}：${shares[index]}\n`).join("");
    displayRoundedTotal(shares.reduce((acc, value) => acc + value, 0n).toString());
    prompt.hidden = true;
    result.hidden = false;
}

pollSelect.addEventListener("change", loadPoll);
optionSelect.addEventListener("change", showParticipants);
splitForm.addEventListener("input", clearResult);
splitForm.addEventListener("keydown", event => {
    if (event.key === "Enter" && event.target.matches("input") && !event.isComposing) calculateSplit();
});
calculate.addEventListener("click", calculateSplit);

function clearInputs() {
    totalInput.value = "";
    defaultWeight.value = "";
    weights.open = false;
    weightList.replaceChildren();
    overrides.clear();
    clearResult();
}

function startFresh() {
    clearInputs();
    pollSelect.value = pollSelect.dataset.initial;
    loadPoll();
}

startFresh();
window.addEventListener("pageshow", event => { if (event.persisted) startFresh(); });
window.addEventListener("pagehide", clearInputs);
