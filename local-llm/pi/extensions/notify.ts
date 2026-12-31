/**
 * Desktop notification when a run that took over 20 s settles (local models can be slow).
 * Uses notify-send when present, else the OSC 777 / OSC 99 (kitty) terminal escape.
 */
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { execFile } from "node:child_process";

const MIN_MS = 20_000;

function notify(title: string, body: string) {
	execFile("notify-send", ["-a", "pi", title, body], (err) => {
		if (!err) return;
		if (process.env.KITTY_WINDOW_ID) process.stdout.write(`\x1b]99;i=1:d=0;${title}\x1b\\\x1b]99;i=1:p=body;${body}\x1b\\`);
		else process.stdout.write(`\x1b]777;notify;${title};${body}\x07`);
	});
}

export default function (pi: ExtensionAPI) {
	let started = 0;
	pi.on("agent_start", async () => { if (!started) started = Date.now(); });
	pi.on("agent_settled", async (_e, ctx) => {
		const took = started ? Date.now() - started : 0;
		started = 0;
		if (ctx.hasUI && took >= MIN_MS) notify("Pi", `Ready for input (${Math.round(took / 1000)} s, ${ctx.model?.id ?? "model"})`);
	});
}
