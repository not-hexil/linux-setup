/**
 * Shared project memory (~/Projects/llm-workspace/memory): after each run that changed a project, record the time,
 * model, files and summary. Search tools come from the "memory" MCP server in ~/.pi/agent/mcp.json.
 */
import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";
import { spawn } from "node:child_process";
import { homedir } from "node:os";
import { join } from "node:path";

const RECORD = join(homedir(), "Projects/llm-workspace/memory/record.py");

function record(mode: "start" | "stop", data: object): Promise<void> {
	return new Promise((done) => {
		const p = spawn("/usr/bin/python3", ["-I", RECORD, mode], { stdio: ["pipe", "ignore", "ignore"], timeout: 15_000 });
		p.on("error", () => done());
		p.on("close", () => done());
		p.stdin.on("error", () => {});
		p.stdin.end(JSON.stringify(data));
	});
}

export default function (pi: ExtensionAPI) {
	let calls: string[] = [];
	let edited: string[] = [];
	let summary = "";
	const session = (ctx: ExtensionContext) => `pi-${ctx.sessionManager.getSessionId()}-${process.pid}`;

	pi.on("before_agent_start", async (_e, ctx) => {
		calls = []; edited = []; summary = "";
		await record("start", { session_id: session(ctx), cwd: ctx.cwd });
	});
	pi.on("tool_call", async (e) => {
		const input = (e.input ?? {}) as Record<string, unknown>;
		calls.push(JSON.stringify(input).slice(0, 4000));
		if ((e.toolName === "edit" || e.toolName === "write") && typeof input.path === "string") edited.push(input.path);
	});
	pi.on("agent_end", async (e) => {
		for (const m of [...e.messages].reverse() as any[]) {
			if (m.role !== "assistant") continue;
			const text = (Array.isArray(m.content) ? m.content : []).filter((b: any) => b.type === "text").map((b: any) => b.text).join("\n").trim();
			if (text) { summary = text; break; }
		}
	});
	pi.on("agent_settled", async (_e, ctx) => {
		await record("stop", { session_id: session(ctx), cwd: ctx.cwd, agent: "pi", model: ctx.model?.id ?? "unknown", calls: calls.join("\n"), edited, summary });
	});
}
