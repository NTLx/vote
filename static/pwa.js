(() => {
    const buildId = document.querySelector('meta[name="vote-build-id"]')?.content;
    const status = document.getElementById("score-offline-status");
    if (!buildId) return;

    const messages = {
        zh: {
            preparing: "离线资源准备中…",
            ready: "离线资源已就绪",
            unsupported: "当前浏览器不支持离线功能",
            secure: "离线功能需要 HTTPS（localhost 除外）",
            failed: "离线资源准备失败，请保持联网后重新打开",
            unavailable: "离线资源尚未就绪，请联网打开一次记分牌"
        },
        en: {
            preparing: "Preparing offline resources…",
            ready: "Offline resources ready",
            unsupported: "Offline features are not supported by this browser",
            secure: "Offline features require HTTPS (except localhost)",
            failed: "Could not prepare offline resources. Reopen while online.",
            unavailable: "Offline resources are not ready. Open the scoreboard online first."
        }
    };

    function setStatus(key) {
        if (!status) return;
        const locale = document.documentElement.lang === "en" ? "en" : "zh";
        status.dataset.l10nTextZh = messages.zh[key];
        status.dataset.l10nTextEn = messages.en[key];
        status.textContent = messages[locale][key];
    }

    async function resourcesReady() {
        try {
            const cache = await caches.open("vote-pwa-" + buildId);
            const marker = await cache.match(new URL("/__vote_pwa_ready__", location.origin).href);
            if (!marker) return false;
            const readiness = await marker.json();
            if (readiness.version !== buildId || !Array.isArray(readiness.assets)) return false;
            const entries = await Promise.all(readiness.assets.map(path =>
                cache.match(new URL(path, location.origin).href)
            ));
            return entries.every(Boolean);
        } catch (_error) {
            return false;
        }
    }

    async function refreshStatus() {
        if (!status) return;
        if (await resourcesReady()) {
            setStatus("ready");
        } else {
            setStatus(navigator.onLine ? "preparing" : "unavailable");
        }
    }

    function watchWorker(worker) {
        if (!worker) return;
        worker.addEventListener("statechange", async () => {
            if (worker.state === "redundant") {
                setStatus(await resourcesReady() ? "ready" : (navigator.onLine ? "failed" : "unavailable"));
            } else {
                refreshStatus();
            }
        });
    }

    async function registerWorker() {
        if (!window.isSecureContext) {
            setStatus("secure");
            return;
        }
        if (!("serviceWorker" in navigator) || !("caches" in window)) {
            setStatus("unsupported");
            return;
        }

        setStatus("preparing");
        await refreshStatus();
        try {
            const registration = await navigator.serviceWorker.register(
                "/sw.js?v=" + encodeURIComponent(buildId),
                { scope: "/", updateViaCache: "none" }
            );
            registration.addEventListener("updatefound", () => watchWorker(registration.installing));
            watchWorker(registration.installing);
            await refreshStatus();
        } catch (_error) {
            setStatus(await resourcesReady() ? "ready" : (navigator.onLine ? "failed" : "unavailable"));
        }
    }

    navigator.serviceWorker?.addEventListener("controllerchange", refreshStatus);
    window.addEventListener("pageshow", refreshStatus);
    window.addEventListener("online", refreshStatus);
    window.addEventListener("offline", refreshStatus);
    window.addEventListener("load", registerWorker, { once: true });
})();
