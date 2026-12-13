const VERSION = new URL(self.location.href).searchParams.get("v") || "dev";
const CACHE_PREFIX = "vote-pwa-";
const CACHE_NAME = CACHE_PREFIX + VERSION;

function versioned(path) {
    return path + "?v=" + encodeURIComponent(VERSION);
}

const PRECACHE_URLS = [
    versioned("/static/site.css"),
    versioned("/static/language.js"),
    versioned("/static/pwa.js"),
    versioned("/static/scoreboard.css"),
    versioned("/static/scoreboard.js"),
    versioned("/static/split.js"),
    versioned("/static/copy-text.js"),
    versioned("/static/manage-polls.js"),
    versioned("/static/favicon.ico"),
    versioned("/static/manifest.webmanifest"),
    versioned("/static/whistle.mp3"),
    "/static/fonts/InterVariable-v4.1.woff2",
    "/static/github-mark-black.png",
    "/static/vote-share.png",
    "/static/pwa/icon.svg",
    "/offline",
    "/offline/scoreboard"
];

async function cacheOfflineResources(reuseCached) {
    const cache = await caches.open(CACHE_NAME);
    const resources = await Promise.all(PRECACHE_URLS.map(async path => {
        const request = new Request(new URL(path, self.location.origin).href, {
            cache: "reload",
            credentials: "same-origin"
        });
        if (reuseCached && await cache.match(request)) return null;
        const response = await fetch(request);
        if (!response.ok || response.type === "opaque") {
            throw new Error("Could not precache " + path + ": " + response.status);
        }
        if ((path === "/offline" || path === "/offline/scoreboard")
            && response.headers.get("X-Vote-Build-Id") !== VERSION) {
            throw new Error("Offline shell build does not match service worker");
        }
        return { request, response };
    }));
    for (const resource of resources) {
        if (resource) await cache.put(resource.request, resource.response);
    }
    await cache.put(
        new URL("/__vote_pwa_ready__", self.location.origin).href,
        new Response(JSON.stringify({ version: VERSION, assets: PRECACHE_URLS }), {
            headers: { "Content-Type": "application/json" }
        })
    );
}

self.addEventListener("install", event => {
    event.waitUntil(cacheOfflineResources(false).catch(async error => {
        await caches.delete(CACHE_NAME);
        throw error;
    }));
});

self.addEventListener("message", event => {
    const [reply] = event.ports;
    if (event.data !== "repair-offline-cache" || !reply) return;
    event.waitUntil(cacheOfflineResources(true).then(
        () => reply.postMessage(true),
        () => reply.postMessage(false)
    ));
});

self.addEventListener("activate", event => {
    event.waitUntil((async () => {
        const names = await caches.keys();
        await Promise.all(names
            .filter(name => name.startsWith(CACHE_PREFIX) && name !== CACHE_NAME)
            .map(name => caches.delete(name)));
        await self.clients.claim();
    })());
});

async function cachedPage(path) {
    const cache = await caches.open(CACHE_NAME);
    return cache.match(new URL(path, self.location.origin).href);
}

async function offlineFallback(path) {
    return (await cachedPage(path)) || new Response(
        "Vote is offline. Reconnect to the server and reload this page.",
        { status: 503, headers: { "Content-Type": "text/plain; charset=utf-8" } }
    );
}

async function networkNavigation(request, fallbackPath) {
    try {
        const response = await fetch(request);
        if (response.status < 500) return response;
    } catch (_error) {
        // The app shell is the fallback when the server cannot be reached.
    }
    return offlineFallback(fallbackPath);
}

async function cacheFirst(request) {
    const cache = await caches.open(CACHE_NAME);
    const cached = await cache.match(request);
    if (cached) return cached;

    const response = await fetch(request);
    if (response.ok && response.type === "basic") {
        await cache.put(request, response.clone());
    }
    return response;
}

self.addEventListener("fetch", event => {
    const request = event.request;
    if (request.method !== "GET") return;

    const url = new URL(request.url);
    if (url.origin !== self.location.origin) return;

    if (request.mode === "navigate") {
        if (url.pathname === "/offline" || url.pathname === "/offline/scoreboard") {
            event.respondWith((async () => {
                return (await cachedPage(url.pathname)) || fetch(request);
            })());
            return;
        }
        if (url.pathname === "/scoreboard") {
            event.respondWith(networkNavigation(request, "/offline/scoreboard"));
            return;
        }
        if (url.pathname === "/") {
            event.respondWith(networkNavigation(request, "/offline"));
            return;
        }
        event.respondWith(networkNavigation(request, "/offline"));
        return;
    }

    if (url.pathname.startsWith("/static/")) {
        event.respondWith(cacheFirst(request));
    }
});
