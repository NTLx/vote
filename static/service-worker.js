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

self.addEventListener("install", event => {
    event.waitUntil((async () => {
        const cache = await caches.open(CACHE_NAME);
        try {
            const resources = await Promise.all(PRECACHE_URLS.map(async path => {
                const request = new Request(new URL(path, self.location.origin).href, {
                    cache: "reload",
                    credentials: "same-origin"
                });
                const response = await fetch(request);
                if (!response.ok || response.type === "opaque") {
                    throw new Error("Could not precache " + path + ": " + response.status);
                }
                return { request, response };
            }));
            for (const resource of resources) {
                await cache.put(resource.request, resource.response);
            }
            await cache.put(
                new URL("/__vote_pwa_ready__", self.location.origin).href,
                new Response(JSON.stringify({ version: VERSION, assets: PRECACHE_URLS }), {
                    headers: { "Content-Type": "application/json" }
                })
            );
        } catch (error) {
            await caches.delete(CACHE_NAME);
            throw error;
        }
    })());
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
