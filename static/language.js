function applyLocalizedAttributes(element, locale) {
    const suffix = locale === "en" ? "-en" : "-zh";
    for (const attribute of element.getAttributeNames()) {
        if (!attribute.startsWith("data-l10n-") || !attribute.endsWith(suffix)) continue;
        const name = attribute.slice("data-l10n-".length, -suffix.length);
        const value = element.getAttribute(attribute);
        if (name === "text") {
            element.textContent = value;
        } else {
            element.setAttribute(name, value);
        }
    }
}

function setSiteLanguage(locale) {
    document.documentElement.lang = locale;
    for (const element of document.querySelectorAll(
        "[data-l10n-text-zh], [data-l10n-aria-label-zh], [data-l10n-placeholder-zh], [data-l10n-title-zh], [data-l10n-data-copy-success-zh]",
    )) {
        applyLocalizedAttributes(element, locale);
    }
}

document.getElementById("language-toggle").addEventListener("click", () => {
    const locale = document.documentElement.lang === "en" ? "zh-CN" : "en";
    document.cookie = `vote_language=${locale}; Path=/; Max-Age=31536000; SameSite=Lax`;
    setSiteLanguage(locale);
});

window.addEventListener("pageshow", () => {
    const prefersEnglish = document.cookie.split(";").some(cookie => cookie.trim() === "vote_language=en");
    const locale = prefersEnglish ? "en" : "zh-CN";
    if (locale !== document.documentElement.lang) setSiteLanguage(locale);
});
