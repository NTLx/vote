const copyButton = document.querySelector("[data-copy-target]");
const copySource = document.getElementById(copyButton.dataset.copyTarget);
const copyStatus = document.getElementById("copy-status");

function showCopyStatus(source, attribute) {
    for (const language of ["zh", "en"]) {
        copyStatus.setAttribute(`data-l10n-text-${language}`, source.getAttribute(`data-l10n-${attribute}-${language}`));
    }
    applyLocalizedAttributes(copyStatus, document.documentElement.lang);
}

copyButton.addEventListener("click", async () => {
    if (navigator.clipboard) {
        try {
            await navigator.clipboard.writeText(copySource.value);
            showCopyStatus(copyButton, "data-copy-success");
            return;
        } catch {
            // Try the selection-based method if the Clipboard API is blocked.
        }
    }

    const wasHidden = copySource.hidden;
    copySource.hidden = false;
    copySource.focus();
    copySource.select();
    copySource.setSelectionRange(0, copySource.value.length);
    let copied = false;
    try {
        copied = document.execCommand("copy");
    } catch {
        // Leave the text selected for manual copying.
    }
    if (copied) {
        copySource.hidden = wasHidden;
        copyButton.focus();
        showCopyStatus(copyButton, "data-copy-success");
    } else {
        showCopyStatus(copyStatus, "data-copy-fallback");
    }
});
