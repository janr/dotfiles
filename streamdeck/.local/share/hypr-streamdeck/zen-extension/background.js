/* global browser, DECK_TOKEN */
let timer;
let publishing = false;
let queued = false;

function refresh() {
    clearTimeout(timer);
    timer = setTimeout(publish, 150);
}

async function publish() {
    if (publishing) {
        queued = true;
        return;
    }
    publishing = true;
    try {
        const windows = await browser.windows.getAll({populate: true, windowTypes: ["normal"]});
        const tabs = windows.filter(window => !window.incognito).slice(0, 32).flatMap(window => {
            const tab = window.tabs.find(tab => tab.active);
            if (!tab?.title || tab.title.length > 1024) return [];
            const icon = tab.favIconUrl ?? "";
            const page = /^https?:\/\//.test(tab.url ?? "") ? new URL(tab.url).origin : "";
            return [{title: tab.title, icon: icon.length <= 16000 ? icon : "", page}];
        });
        await fetch("http://127.0.0.1:48173/zen-favicons", {
            method: "POST",
            headers: {"Authorization": `Bearer ${DECK_TOKEN}`, "Content-Type": "application/json"},
            body: JSON.stringify(tabs),
            signal: AbortSignal.timeout(2000),
        });
    } catch {
        // The Deck controller isn't necessarily running. Try on the next event/heartbeat.
    } finally {
        publishing = false;
        if (queued) {
            queued = false;
            refresh();
        }
    }
}

browser.tabs.onActivated.addListener(refresh);
browser.tabs.onUpdated.addListener((_id, changes, tab) => {
    if (tab.active && ("favIconUrl" in changes || "title" in changes || "url" in changes)) refresh();
});
browser.tabs.onRemoved.addListener(refresh);
browser.windows.onCreated.addListener(refresh);
browser.windows.onRemoved.addListener(refresh);
setInterval(refresh, 5000);
refresh();
