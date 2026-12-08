const board = document.querySelector(".scoreboard");
const reducedMotion = matchMedia("(prefers-reduced-motion: reduce)");
const whistle = document.getElementById("score-whistle");
const audio = document.getElementById("score-audio");
const audioError = board.querySelector(".score-audio-error");
const fullscreen = document.getElementById("score-fullscreen");
const siteHeader = document.querySelector(".site-header");
const targetInput = document.getElementById("score-target");
const targetError = document.getElementById("score-target-error");
const scoreValues = Array.from(board.querySelectorAll(".score-value"));

function updateScoreHighlights() {
    const target = targetInput.validity.valid ? targetInput.valueAsNumber : NaN;
    const scores = scoreValues.map(output => Number(output.value));
    scoreValues.forEach((output, index) => {
        const side = output.closest(".score-side");
        side.classList.toggle("is-leading", scores[index] > scores[1 - index]);
        side.classList.toggle("at-game-point", scores[index] >= target);
    });
}

targetInput.addEventListener("input", () => {
    const valid = targetInput.validity.valid;
    targetInput.setAttribute("aria-invalid", String(!valid));
    targetError.hidden = valid;
    updateScoreHighlights();
});

function setWhistle(blown) {
    board.classList.toggle("whistle-blown", blown);
    board.querySelector(".score-pending").hidden = blown;
    board.querySelector(".score-blown").hidden = !blown;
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
    top.firstElementChild.textContent = next;
    bottom.firstElementChild.textContent = next;
    if (reducedMotion.matches) return;

    // For an upward flip, the bottom folds up and the new top opens upward.
    const [outgoing, incoming] = delta > 0 ? [bottom, top] : [top, bottom];
    const departing = outgoing.cloneNode(true);
    const opening = incoming.cloneNode(true);
    departing.firstElementChild.textContent = previous;
    incoming.firstElementChild.textContent = previous;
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
            incoming.firstElementChild.textContent = next;
            opening.remove();
        };
}

for (const side of board.querySelectorAll(".score-side")) {
    const output = side.querySelector(".score-value");
    const face = side.querySelector(".score-face");
    const digits = face.querySelectorAll(".score-digit");
    let gesture;

    function changeScore(delta) {
        const previous = output.value;
        const next = String(Math.max(0, Math.min(99, Number(previous) + delta))).padStart(2, "0");
        if (next === previous) return;
        output.value = next;
        updateScoreHighlights();
        if (delta > 0) setWhistle(false);
        digits.forEach((digit, index) => showDigit(digit, previous[index], next[index], delta));
    }

    for (const button of side.querySelectorAll("[data-delta]")) {
        button.addEventListener("click", () => changeScore(Number(button.dataset.delta)));
    }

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
    if (event.key === "Escape" && board.classList.contains("score-viewport")) {
        board.classList.remove("score-viewport");
        fullscreen.focus({ preventScroll: true });
        syncFullscreen();
    }
});

let buttonFeedback;
board.addEventListener("click", event => {
    const button = event.target.closest("button");
    if (!button) return;
    buttonFeedback?.cancel();
    buttonFeedback = button.animate(reducedMotion.matches ? [
        { filter: "brightness(.82)" }, { filter: "brightness(1)" },
    ] : [
        { transform: "scale(.92)", filter: "brightness(.88)" },
        { transform: "scale(1)", filter: "brightness(1)" },
    ], { duration: 210, easing: "cubic-bezier(.2, .75, .35, 1)" });
});
