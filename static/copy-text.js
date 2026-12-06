const copyButton = document.querySelector("[data-copy-target]");
const copySource = document.getElementById(copyButton.dataset.copyTarget);
const copyStatus = document.getElementById("copy-status");

copyButton.addEventListener("click", async () => {
    if (navigator.clipboard) {
        try {
            await navigator.clipboard.writeText(copySource.value);
            copyStatus.textContent = copyButton.dataset.copySuccess;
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
        copyStatus.textContent = copyButton.dataset.copySuccess;
    } else {
        copyStatus.textContent = "内容已选中，请使用浏览器的复制功能。";
    }
});
