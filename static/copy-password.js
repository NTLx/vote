const password = document.getElementById("new-password");
const copyButton = document.getElementById("copy-password");
const status = document.getElementById("copy-status");

copyButton.addEventListener("click", async () => {
    if (navigator.clipboard) {
        try {
            await navigator.clipboard.writeText(password.value);
            status.textContent = "密码已复制。";
            return;
        } catch {
            // Some browsers block the Clipboard API despite exposing it.
        }
    }

    password.focus();
    password.select();
    password.setSelectionRange(0, password.value.length);
    if (document.execCommand("copy")) {
        status.textContent = "密码已复制。";
    } else {
        status.textContent = "密码已选中，请使用浏览器的复制功能。";
    }
});
