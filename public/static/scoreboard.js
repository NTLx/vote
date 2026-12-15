const board = document.querySelector(".scoreboard");
const reducedMotion = matchMedia("(prefers-reduced-motion: reduce)");
const whistle = document.getElementById("score-whistle");
const audio = document.getElementById("score-audio");
const audioError = board.querySelector(".score-audio-error");
const resetButton = document.getElementById("score-reset");
const resetDialog = document.getElementById("score-reset-dialog");
const fullscreen = document.getElementById("score-fullscreen");
const siteHeader = document.querySelector(".site-header");
const targetSelect = document.getElementById("score-target");
const targetInput = document.getElementById("score-target-custom");
const targetError = document.getElementById("score-target-error");
const scoreValues = Array.from(board.querySelectorAll(".score-value"));
const numeralOffsets = [];

const notes = board.querySelectorAll(".score-notes p");
const noteSizes = new ResizeObserver(() => {
    for (const note of notes) {
        const distance = note.firstElementChild.scrollWidth - note.clientWidth;
        note.classList.toggle("is-scrolling", distance > 0);
        if (distance > 0) {
            note.style.setProperty("--score-note-overflow", `${distance}px`);
            note.style.setProperty("--score-note-duration", `${Math.max(4, distance / 30 + 2)}s`);
            note.tabIndex = 0;
        } else {
            note.removeAttribute("tabindex");
        }
    }
});
for (const note of notes) {
    noteSizes.observe(note);
    noteSizes.observe(note.firstElementChild);
}

function setNumeral(span, value) {
    span.textContent = value;
    const offset = numeralOffsets[value];
    if (!offset) return;
    span.style.setProperty("--ink-x", `${offset.x}em`);
    span.style.setProperty("--ink-y", `${offset.y}em`);
}

async function measureNumerals() {
    const digits = "0123456789";
    const sampleSize = 1000;
    const { fontWeight, fontFamily } = getComputedStyle(board.querySelector(".score-half > span"));
    const font = `${fontWeight} ${sampleSize}px ${fontFamily}`;
    // On a font load failure, measure the fallback that the cards will display.
    await document.fonts.load(font, digits).catch(() => {});
    const context = document.createElement("canvas").getContext("2d");
    if (!context) return;
    context.font = font;
    const boxes = Array.from(digits, digit => context.measureText(digit));
    const width = Math.max(...boxes.map(box => box.actualBoundingBoxLeft + box.actualBoundingBoxRight));
    const height = Math.max(...boxes.map(box => box.actualBoundingBoxAscent + box.actualBoundingBoxDescent));
    if (!(width > 0 && height > 0)) return;

    // Size all digits for the largest ink box, then center each visible glyph in its card.
    board.style.setProperty("--score-ink-width", width / sampleSize);
    board.style.setProperty("--score-ink-height", height / sampleSize);
    boxes.forEach((box, index) => {
        numeralOffsets[index] = {
            x: (box.width + box.actualBoundingBoxLeft - box.actualBoundingBoxRight) / (2 * sampleSize),
            y: (box.actualBoundingBoxAscent - box.actualBoundingBoxDescent -
                box.fontBoundingBoxAscent + box.fontBoundingBoxDescent) / (2 * sampleSize) || 0,
        };
    });
    for (const span of board.querySelectorAll(".score-half > span")) setNumeral(span, span.textContent);
}

measureNumerals();

function updateScoreHighlights() {
    let targetValue = targetSelect.value;
    if (targetValue === "custom") targetValue = targetInput.validity.valid ? targetInput.value : "";
    const target = targetValue ? Number(targetValue) : NaN;
    const scores = scoreValues.map(output => Number(output.value));
    scoreValues.forEach((output, index) => {
        const side = output.closest(".score-side");
        side.classList.toggle("is-leading", scores[index] > scores[1 - index]);
        side.classList.toggle("at-game-point", scores[index] >= target);
    });
}

function syncTarget() {
    const custom = targetSelect.value === "custom";
    targetInput.hidden = targetInput.disabled = !custom;
    const invalid = custom && !targetInput.validity.valid;
    targetInput.setAttribute("aria-invalid", String(invalid));
    targetError.hidden = !invalid;
    updateScoreHighlights();
}

targetSelect.addEventListener("change", syncTarget);
targetInput.addEventListener("input", syncTarget);
syncTarget();

function setWhistle(blown) {
    whistle.classList.toggle("is-blown", blown);
    whistle.setAttribute("aria-describedby", blown ? "score-whistle-blown" : "score-whistle-pending");
}

whistle.addEventListener("click", () => {
    setWhistle(true);
    audioError.hidden = true;
    audio.currentTime = 0;
    audio.play().catch(error => {
        if (error.name !== "AbortError") audioError.hidden = false;
    });
});

function showDigit(digit, previous, next, delta) {
    if (previous === next) return;
    for (const flap of digit.querySelectorAll(".score-flap")) {
        flap.getAnimations().forEach(animation => animation.cancel());
        flap.remove();
    }
    const [top, bottom] = digit.children;
    setNumeral(top.firstElementChild, next);
    setNumeral(bottom.firstElementChild, next);
    if (reducedMotion.matches) return;

    // For an upward flip, the bottom folds up and the new top opens upward.
    const [outgoing, incoming] = delta > 0 ? [bottom, top] : [top, bottom];
    const departing = outgoing.cloneNode(true);
    const opening = incoming.cloneNode(true);
    setNumeral(departing.firstElementChild, previous);
    setNumeral(incoming.firstElementChild, previous);
    departing.classList.add("score-flap");
    opening.classList.add("score-flap");
    digit.append(departing, opening);

    // Fold away from the viewer so perspective doesn't push the edge the other way.
    const edge = delta > 0 ? -90 : 90;
    departing.animate([
        { transform: "rotateX(0deg)", filter: "brightness(1)" },
        { transform: `rotateX(${edge}deg)`, filter: "brightness(.58)" },
    ], { duration: 155, easing: "cubic-bezier(.55, .04, .85, .55)" })
        .onfinish = () => departing.remove();
    opening.animate([
        { transform: `rotateX(${-edge}deg)`, filter: "brightness(.65)" },
        { transform: "rotateX(0deg)", filter: "brightness(1)" },
    ], { delay: 155, duration: 235, easing: "cubic-bezier(.17, .66, .32, 1)", fill: "backwards" })
        .onfinish = () => {
            if (!opening.isConnected) return;
            setNumeral(incoming.firstElementChild, next);
            opening.remove();
        };
}

function setScore(output, next) {
    const previous = output.value;
    if (next === previous) return false;
    output.value = next;
    const digits = output.closest(".score-face").querySelectorAll(".score-digit");
    const direction = next > previous ? 1 : -1;
    digits.forEach((digit, index) => showDigit(digit, previous[index], next[index], direction));
    return true;
}

resetButton.addEventListener("click", () => resetDialog.showModal());
resetDialog.querySelector("form").addEventListener("submit", event => {
    if (event.submitter?.value !== "reset") return;
    scoreValues.forEach(output => setScore(output, "00"));
    updateScoreHighlights();
    setWhistle(false);
});

for (const side of board.querySelectorAll(".score-side")) {
    const output = side.querySelector(".score-value");
    const face = side.querySelector(".score-face");
    let gesture;

    function changeScore(delta) {
        if (resetDialog.open) return;
        const next = String(Math.max(0, Math.min(99, Number(output.value) + delta))).padStart(2, "0");
        if (!setScore(output, next)) return;
        updateScoreHighlights();
        if (delta > 0) setWhistle(false);
    }

    for (const button of side.querySelectorAll("[data-delta]")) {
        button.addEventListener("click", () => changeScore(Number(button.dataset.delta)));
    }

    // Keep the browser's tap recognizer from carrying a score swipe into the next button tap.
    face.addEventListener("touchstart", event => event.preventDefault(), { passive: false });
    face.addEventListener("pointerdown", event => {
        if ((event.pointerType !== "touch" && event.pointerType !== "pen") || !event.isPrimary) return;
        gesture = { id: event.pointerId, x: event.clientX, y: event.clientY };
        face.setPointerCapture(event.pointerId);
    });
    face.addEventListener("pointerup", event => {
        if (gesture?.id !== event.pointerId) return;
        const dx = event.clientX - gesture.x;
        const dy = event.clientY - gesture.y;
        gesture = undefined;
        if (Math.abs(dy) >= 24 && Math.abs(dy) > Math.abs(dx)) changeScore(dy < 0 ? 1 : -1);
    });
    face.addEventListener("lostpointercapture", event => {
        if (gesture?.id === event.pointerId) gesture = undefined;
    });
}

function syncFullscreen() {
    const viewportMode = board.classList.contains("score-viewport");
    const expanded = viewportMode || document.fullscreenElement === board;
    board.classList.toggle("is-expanded", expanded);
    fullscreen.querySelector(".score-expand").hidden = expanded;
    fullscreen.querySelector(".score-collapse").hidden = !expanded;
    siteHeader.inert = viewportMode;
}

let switchingFullscreen = false;
fullscreen.addEventListener("click", async () => {
    if (switchingFullscreen) return;
    switchingFullscreen = true;
    try {
        if (document.fullscreenElement === board) {
            await document.exitFullscreen();
        } else if (board.classList.contains("score-viewport")) {
            board.classList.remove("score-viewport");
        } else {
            try {
                if (document.fullscreenEnabled && board.requestFullscreen) {
                    await board.requestFullscreen();
                } else {
                    board.classList.add("score-viewport");
                }
            } catch {
                board.classList.add("score-viewport");
            }
        }
    } finally {
        syncFullscreen();
        switchingFullscreen = false;
    }
});
document.addEventListener("fullscreenchange", syncFullscreen);
document.addEventListener("keydown", event => {
    if (event.key === "Escape" && !resetDialog.open && board.classList.contains("score-viewport")) {
        board.classList.remove("score-viewport");
        fullscreen.focus({ preventScroll: true });
        syncFullscreen();
    }
});

const buttonFeedback = new WeakMap();
board.addEventListener("click", event => {
    const button = event.target.closest("button");
    if (!button) return;
    buttonFeedback.get(button)?.cancel();
    const feedback = button.animate([
        { filter: "brightness(.82)" }, { filter: "brightness(1)" },
    ], { duration: 210, easing: "cubic-bezier(.2, .75, .35, 1)" });
    buttonFeedback.set(button, feedback);
});
