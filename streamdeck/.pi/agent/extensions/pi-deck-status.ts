import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { mkdirSync, readFileSync, renameSync, rmSync, writeFileSync } from "node:fs";
import { join } from "node:path";

// The controller reads only local process identity and state, not prompts or output.
export default function (pi: ExtensionAPI) {
	const runtime = process.env.XDG_RUNTIME_DIR;
	if (process.platform !== "linux" || !runtime || !process.env.KITTY_WINDOW_ID) return;
	const dir = join(runtime, "hypr-streamdeck-pi");
	const file = join(dir, `${process.pid}.json`);
	const tmp = `${file}.tmp`;
	let start: string | undefined;
	let run = 0;
	let working = false;
	let state: "working" | "done" | "idle" = "idle";
	let modelId: string | undefined;

	function publish(nextState = state) {
		state = nextState;
		if (!start) return;
		try {
			writeFileSync(tmp, JSON.stringify({ start, state, run, modelId, thinkingLevel: pi.getThinkingLevel() }), { mode: 0o600 });
			renameSync(tmp, file);
		} catch {
			// The display is optional; never interrupt Pi if the runtime directory fails.
		}
	}

	pi.on("session_start", (_event, ctx) => {
		if (ctx.mode !== "tui") return;
		try {
			const stat = readFileSync("/proc/self/stat", "utf8");
			start = stat.slice(stat.lastIndexOf(")") + 1).trim().split(/\s+/)[19];
			mkdirSync(dir, { mode: 0o700, recursive: true });
			// Keep completion IDs distinct across /reload in the same process.
			run = Date.now();
			modelId = ctx.model?.id;
			publish("idle");
		} catch {
			start = undefined;
		}
	});
	function markWorking() {
		if (!working) run += 1;
		working = true;
		publish("working");
	}
	pi.on("model_select", (event) => {
		modelId = event.model.id;
		publish();
	});
	pi.on("thinking_level_select", () => publish());
	pi.on("before_agent_start", markWorking);
	pi.on("agent_start", markWorking);
	pi.on("agent_settled", (event) => {
		if (!working) return;
		working = false;
		publish(event.aborted ? "idle" : "done");
	});
	pi.on("session_shutdown", () => {
		if (!start) return;
		start = undefined;
		for (const path of [file, tmp]) {
			try { rmSync(path, { force: true }); } catch { /* best effort */ }
		}
	});
}
