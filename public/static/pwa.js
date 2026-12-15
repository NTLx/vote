(() => {
    const buildId = document.querySelector('meta[name="vote-build-id"]')?.content;
    const status = document.getElementById("score-offline-status");
    if (!buildId) return;
    const preparationTimeout = 30000;
    let registration;
    let preparationTimer;
    let repair;
    let statusRevision = 0;

    const messages = {
        zh: {
            preparing: "离线资源准备中…",
            ready: "离线资源已就绪",
            waiting: "离线更新已下载，关闭本站所有页面后生效",
            unsupported: "当前浏览器不支持离线功能",
            secure: "离线功能需要 HTTPS（localhost 除外）",
            failed: "离线资源准备失败，请保持联网后重新打开",
            unavailable: "离线资源尚未就绪，请联网打开一次记分牌"
        },
        en: {
            preparing: "Preparing offline resources…",
            ready: "Offline resources ready",
            waiting: "Offline update downloaded. Close all Vote pages to apply it.",
            unsupported: "Offline features are not supported by this browser",
            secure: "Offline features require HTTPS (except localhost)",
            failed: "Could not prepare offline resources. Reopen while online.",
            unavailable: "Offline resources are not ready. Open the scoreboard online first."
        }
    };

    function setStatus(key) {
        if (!status) return;
        if (key === "preparing") {
            preparationTimer ??= setTimeout(() => setStatus(failureStatus()), preparationTimeout);
        } else {
            clearTimeout(preparationTimer);
            preparationTimer = undefined;
        }
        const locale = document.documentElement.lang === "en" ? "en" : "zh";
        status.dataset.l10nTextZh = messages.zh[key];
        status.dataset.l10nTextEn = messages.en[key];
        status.textContent = messages[locale][key];
    }

    function failureStatus() {
        return navigator.onLine ? "failed" : "unavailable";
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

    function matchesBuild(worker) {
        return worker && new URL(worker.scriptURL).searchParams.get("v") === buildId;
    }

    function repairResources(worker) {
        repair ??= new Promise(resolve => {
            const channel = new MessageChannel();
            const finish = result => {
                clearTimeout(timer);
                channel.port1.close();
                resolve(result);
            };
            const timer = setTimeout(() => finish(false), preparationTimeout);
            channel.port1.onmessage = event => finish(event.data === true);
            try {
                worker.postMessage("repair-offline-cache", [channel.port2]);
            } catch (_error) {
                finish(false);
            }
        }).finally(() => { repair = undefined; });
        return repair;
    }

    async function refreshStatus() {
        if (!status || !registration) return;
        const revision = ++statusRevision;
        const ready = await resourcesReady();
        if (revision !== statusRevision) return;
        const { active, installing, waiting } = registration;
        if (ready) {
            setStatus(matchesBuild(waiting) && active && !matchesBuild(active) ? "waiting" : "ready");
            return;
        }
        if (!navigator.onLine || (!installing && !matchesBuild(active))) {
            setStatus(failureStatus());
            return;
        }
        setStatus("preparing");
        if (!installing) {
            const repaired = await repairResources(active);
            if (revision === statusRevision) setStatus(repaired ? "ready" : failureStatus());
        }
    }

    function watchWorker(worker) {
        if (!worker) return;
        worker.addEventListener("statechange", refreshStatus);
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
        try {
            registration = await navigator.serviceWorker.register(
                "/sw.js?v=" + encodeURIComponent(buildId),
                { scope: "/", updateViaCache: "none" }
            );
            registration.addEventListener("updatefound", () => watchWorker(registration.installing));
            watchWorker(registration.installing);
            await refreshStatus();
        } catch (_error) {
            setStatus(await resourcesReady() ? "ready" : failureStatus());
        }
    }

    navigator.serviceWorker?.addEventListener("controllerchange", refreshStatus);
    window.addEventListener("pageshow", refreshStatus);
    window.addEventListener("online", refreshStatus);
    window.addEventListener("offline", refreshStatus);
    registerWorker();
})();
