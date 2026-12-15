const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const workerSource = fs.readFileSync(path.join(__dirname, "../public/static/service-worker.js"), "utf8");
const languageSource = fs.readFileSync(path.join(__dirname, "../public/static/language.js"), "utf8");

function loadWorker(workerBuild, serverBuild) {
    const listeners = new Map();
    const entries = new Map();
    const deletedCaches = [];
    const cache = {
        async match(request) {
            return entries.get(typeof request === "string" ? request : request.url) || null;
        },
        async put(request, response) {
            entries.set(typeof request === "string" ? request : request.url, response);
        }
    };
    const context = {
        self: {
            location: new URL("https://vote.test/sw.js?v=" + encodeURIComponent(workerBuild)),
            clients: { claim: async () => {} },
            addEventListener(name, handler) {
                listeners.set(name, handler);
            }
        },
        caches: {
            async open() {
                return cache;
            },
            async delete(name) {
                deletedCaches.push(name);
                entries.clear();
                return true;
            },
            async keys() {
                return [];
            }
        },
        Request,
        Response,
        URL,
        fetch: async request => {
            const pathname = new URL(request.url).pathname;
            const headers = {};
            if (pathname === "/offline" || pathname === "/offline/scoreboard") {
                headers["X-Vote-Build-Id"] = serverBuild;
            }
            return new Response("resource:" + pathname, { status: 200, headers });
        }
    };
    vm.runInNewContext(workerSource, context);
    return { listeners, entries, deletedCaches };
}

test("service worker rejects offline HTML from a different build", async () => {
    const worker = loadWorker("build-old", "build-new");
    const event = {
        waitUntil(promise) {
            this.promise = promise;
        }
    };
    worker.listeners.get("install")(event);

    await assert.rejects(event.promise, /Offline shell build does not match service worker/);
    assert.deepEqual(worker.deletedCaches, ["vote-pwa-build-old"]);
    assert.equal(worker.entries.has("https://vote.test/__vote_pwa_ready__"), false);
});

test("service worker marks matching offline resources ready", async () => {
    const worker = loadWorker("build-current", "build-current");
    const event = {
        waitUntil(promise) {
            this.promise = promise;
        }
    };
    worker.listeners.get("install")(event);
    await event.promise;

    const marker = worker.entries.get("https://vote.test/__vote_pwa_ready__");
    assert.ok(marker);
    const readiness = await marker.json();
    assert.equal(readiness.version, "build-current");
    assert.ok(readiness.assets.includes("/offline"));
    assert.ok(readiness.assets.includes("/offline/scoreboard"));
});

test("language toggle updates bilingual activity text without reloading", () => {
    const attributes = new Map([
        ["data-l10n-text-zh", "张三"],
        ["data-l10n-text-en", "Zhang San"]
    ]);
    const element = {
        textContent: "张三",
        getAttributeNames() {
            return [...attributes.keys()];
        },
        getAttribute(name) {
            return attributes.get(name);
        },
        setAttribute(name, value) {
            attributes.set(name, value);
        }
    };
    let toggle;
    const document = {
        documentElement: { lang: "zh-CN" },
        cookie: "",
        getElementById(id) {
            assert.equal(id, "language-toggle");
            return {
                addEventListener(eventName, handler) {
                    assert.equal(eventName, "click");
                    toggle = handler;
                }
            };
        },
        querySelectorAll(selector) {
            assert.match(selector, /data-l10n-text-zh/);
            return [element];
        }
    };
    const window = { addEventListener() {} };
    const context = vm.createContext({ document, window });
    vm.runInNewContext(languageSource, context);

    toggle();
    assert.equal(document.documentElement.lang, "en");
    assert.equal(element.textContent, "Zhang San");
    toggle();
    assert.equal(document.documentElement.lang, "zh-CN");
    assert.equal(element.textContent, "张三");
});
