/* global chrome, DECK_TOKEN */
importScripts("config.js");

const heartbeat = "stream-deck-favicons";
let timer;
let publishing = false;
let queued = false;

function refresh() {
    clearTimeout(timer);
    timer = setTimeout(publish, 150);
}

async function readIcon(tab) {
    if (!tab.favIconUrl || !/^https?:\/\//.test(tab.url ?? "")) return "";
    try {
        // Ask Chrome's local favicon cache; do not fetch the site's icon URL.
        const url = new URL(chrome.runtime.getURL("/_favicon/"));
        url.searchParams.set("pageUrl", tab.url);
        url.searchParams.set("size", "32");
        const response = await fetch(url, {signal: AbortSignal.timeout(1500)});
        if (!response.ok) return "";
        const bytes = new Uint8Array(await response.arrayBuffer());
        return bytes.length > 0 && bytes.length <= 11900
            ? "data:image/png;base64," + btoa(String.fromCharCode(...bytes)) : "";
    } catch {
        return "";
    }
}

async function publish() {
    if (publishing) {
        queued = true;
        return;
    }
    publishing = true;
    try {
        const tabs = await chrome.tabs.query({active: true, windowType: "normal"});
        const icons = await Promise.all(tabs.filter(tab => !tab.incognito &&
            tab.title && tab.title.length <= 1024).slice(0, 32).map(async tab => ({
                title: tab.title, icon: await readIcon(tab),
            })));
        await fetch("http://127.0.0.1:48173/chrome-favicons", {
            method: "POST",
            headers: {"Authorization": `Bearer ${DECK_TOKEN}`, "Content-Type": "application/json"},
            body: JSON.stringify(icons),
            signal: AbortSignal.timeout(2000),
        });
    } catch {
        // The controller may be stopped; retry on the next event or alarm.
    } finally {
        publishing = false;
        if (queued) {
            queued = false;
            refresh();
        }
    }
}

async function ensureHeartbeat() {
    if (!await chrome.alarms.get(heartbeat)) {
        await chrome.alarms.create(heartbeat, {periodInMinutes: 0.5});
    }
}

chrome.alarms.onAlarm.addListener(alarm => {
    if (alarm.name === heartbeat) refresh();
});
chrome.tabs.onActivated.addListener(refresh);
chrome.tabs.onUpdated.addListener((_id, changes, tab) => {
    if (tab.active && ("favIconUrl" in changes || "title" in changes || "url" in changes)) refresh();
});
chrome.tabs.onRemoved.addListener(refresh);
chrome.windows.onCreated.addListener(refresh);
chrome.windows.onRemoved.addListener(refresh);
void ensureHeartbeat().catch(console.error);
refresh();
