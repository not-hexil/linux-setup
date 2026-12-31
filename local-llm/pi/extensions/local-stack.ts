/**
 * Local llama-swap stack: role switching and model status.
 *
 *   /role [name]        switch model + thinking level by phase-1 role (no arg: pick from a list)
 *   /swap               show what llama-swap has loaded
 *   /swap unload [id]   unload one model, or all
 *
 * Footer shows the role and the model llama-swap has loaded (refreshed after each run).
 * The API key is read from ~/.config/llama-swap/env and never shown.
 */
import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";
import { readFileSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";

const BASE = (process.env.LLAMA_SWAP_URL ?? "http://127.0.0.1:8080").replace(/\/$/, "");
const PROVIDER = "local";

type Level = "off" | "low" | "medium" | "high" | "xhigh" | "max";
const ROLES: Record<string, { model: string; thinking: Level; use: string }> = {
	coder:    { model: "inkling-2-mini-gsq",     thinking: "medium", use: "code drafts, concurrency" },
	reviewer: { model: "inkling-2-mini-gsq",     thinking: "high",   use: "critique of plans and code" },
	ui:       { model: "inkling-2-mini-gsq",     thinking: "medium", use: "HTML/CSS/JS" },
	"ui-2":   { model: "qwen4-35b-a3b",          thinking: "medium", use: "second UI draft, bare-metal 2nd opinion" },
	planner:  { model: "qwen4-35b-a3b",          thinking: "high",   use: "plans, architecture, long context (128K)" },
	analyst:  { model: "qwen4-35b-a3b",          thinking: "high",   use: "analysis, long-context reading" },
	fast:     { model: "gemma-4-12b",            thinking: "off",    use: "summaries, boilerplate, extraction" },
	vision:   { model: "gemma-4-12b",            thinking: "off",    use: "screenshots, diagrams" },
	docs:     { model: "gemma-4-12b",            thinking: "off",    use: "long-form docs" },
};

function apiKey(): string {
	if (process.env.LLAMA_SWAP_API_KEY) return process.env.LLAMA_SWAP_API_KEY;
	try {
		const env = readFileSync(join(homedir(), ".config/llama-swap/env"), "utf8");
		const m = env.match(/^\s*(?:export\s+)?LLAMA_SWAP_API_KEY=["']?([^"'\n]+)["']?/m);
		return m?.[1] ?? "";
	} catch {
		return "";
	}
}

async function swap(path: string, method = "GET"): Promise<any> {
	const key = apiKey();
	const res = await fetch(`${BASE}${path}`, {
		method,
		headers: key ? { Authorization: `Bearer ${key}` } : {},
		signal: AbortSignal.timeout(10_000),
	});
	const text = await res.text();
	if (!res.ok) throw new Error(`llama-swap ${method} ${path}: HTTP ${res.status} ${text.slice(0, 200)}`);
	try { return JSON.parse(text); } catch { return text; }
}

async function loaded(): Promise<string[]> {
	const r = await swap("/running");
	return (r?.running ?? []).map((m: any) => `${m.model}${m.state && m.state !== "ready" ? ` (${m.state})` : ""}`);
}

export default function (pi: ExtensionAPI) {
	let role: string | undefined;

	async function refresh(ctx: ExtensionContext) {
		if (!ctx.hasUI) return;
		let gpu = "?";
		try { gpu = (await loaded()).join(", ") || "none"; } catch { gpu = "llama-swap down"; }
		ctx.ui.setStatus("local-stack", `${role ? `role ${role} · ` : ""}gpu: ${gpu}`);
	}

	async function applyRole(name: string, ctx: ExtensionContext): Promise<boolean> {
		const r = ROLES[name];
		if (!r) { ctx.ui.notify(`Unknown role "${name}". Roles: ${Object.keys(ROLES).join(", ")}`, "error"); return false; }
		const model = ctx.modelRegistry.find(PROVIDER, r.model);
		if (!model) { ctx.ui.notify(`Model ${PROVIDER}/${r.model} missing from ~/.pi/agent/models.json`, "error"); return false; }
		if (!(await pi.setModel(model))) { ctx.ui.notify(`Cannot select ${r.model} (auth?)`, "error"); return false; }
		pi.setThinkingLevel(r.thinking);
		role = name;
		ctx.ui.notify(`role ${name}: ${r.model}, thinking ${pi.getThinkingLevel()} (first request loads it)`, "info");
		await refresh(ctx);
		return true;
	}

	pi.registerCommand("role", {
		description: "Switch to a phase-1 role: model + thinking level",
		getArgumentCompletions: (prefix) => {
			const items = Object.entries(ROLES)
				.filter(([k]) => k.startsWith(prefix))
				.map(([k, v]) => ({ value: k, label: `${k}  ${v.model} · ${v.use}` }));
			return items.length ? items : null;
		},
		handler: async (args, ctx) => {
			let name = args.trim();
			if (!name) {
				const pick = await ctx.ui.select("Role", Object.entries(ROLES).map(([k, v]) => `${k} — ${v.model} (${v.use})`));
				if (!pick) return;
				name = pick.split(" ")[0];
			}
			await applyRole(name, ctx);
		},
	});

	pi.registerCommand("swap", {
		description: "llama-swap: status | unload [model]",
		getArgumentCompletions: (prefix) => {
			const items = ["status", "unload"].filter((s) => s.startsWith(prefix)).map((s) => ({ value: s, label: s }));
			return items.length ? items : null;
		},
		handler: async (args, ctx) => {
			const [cmd = "status", target] = args.trim().split(/\s+/).filter(Boolean);
			try {
				if (cmd === "unload") {
					const id = target ? (ROLES[target]?.model ?? target) : undefined;
					await swap(id ? `/api/models/unload/${encodeURIComponent(id)}` : "/api/models/unload", "POST");
					ctx.ui.notify(`unloaded ${id ?? "all models"}`, "info");
				} else {
					const now = await loaded();
					ctx.ui.notify(`llama-swap loaded: ${now.join(", ") || "none"}`, "info");
				}
			} catch (e: any) {
				ctx.ui.notify(String(e?.message ?? e), "error");
			}
			await refresh(ctx);
		},
	});

	pi.on("session_start", async (_e, ctx) => {
		const cur = ctx.model;
		if (cur?.provider === PROVIDER) role = Object.keys(ROLES).find((k) => ROLES[k].model === cur.id);
		await refresh(ctx);
	});
	pi.on("model_select", async (e, ctx) => {
		if (role && ROLES[role]?.model !== e.model.id) role = undefined;
		await refresh(ctx);
	});
	pi.on("agent_settled", async (_e, ctx) => { await refresh(ctx); });
}
