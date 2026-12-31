/**
 * Guard rails for local agents.
 *
 * - Asks before risky bash (rm -r, sudo, force push, hard reset, dd/mkfs, curl|sh, chmod 777...).
 *   Without a UI (print/json mode) those commands are blocked.
 * - Blocks reading secrets (llama-swap key, SSH/GPG keys, cloud credentials) with any tool,
 *   so a prompt-injected page cannot get them into a web_fetch URL.
 * - Blocks write/edit inside .git/ and node_modules/, and of secret files.
 */
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { homedir } from "node:os";
import { resolve } from "node:path";

const HOME = homedir();

const RISKY: [RegExp, string][] = [
	[/\brm\s+(-[a-zA-Z]*[rR]|--recursive)/, "recursive delete"],
	[/\bsudo\b|\bdoas\b|\bpkexec\b/, "root"],
	[/\bgit\s+push\b.*(--force\b|-f\b|--force-with-lease)/, "force push"],
	[/\bgit\s+(reset\s+--hard|clean\s+-[a-zA-Z]*f|checkout\s+--\s|restore\s+\.|stash\s+(drop|clear)|branch\s+-D)/, "discards git work"],
	[/\b(dd\s+.*of=|mkfs|wipefs|fdisk|parted|shred)\b/, "disk write"],
	[/\b(curl|wget)\b[^|]*\|\s*(sudo\s+)?(ba|z|fi)?sh\b/, "pipe download to shell"],
	[/\bchmod\s+(-R\s+)?[0-7]*777\b|\bchown\s+-R\b/, "permissions"],
	[/\b(systemctl|kill|pkill|killall)\b/, "process/service control"],
	[/>\s*\/dev\/sd|>\s*\/etc\//, "write to device or /etc"],
];

const SECRETS = [
	`${HOME}/.config/llama-swap/env`,
	`${HOME}/.config/searxng/settings.yml`,
	`${HOME}/.ssh/`,
	`${HOME}/.gnupg/`,
	`${HOME}/.aws/`,
	`${HOME}/.config/gcloud/`,
	`${HOME}/.netrc`,
	`${HOME}/.git-credentials`,
	`${HOME}/.cache/huggingface/token`,
	`${HOME}/.pi/agent/auth.json`,
];
const SECRET_WORDS = [".config/llama-swap/env", "LLAMA_SWAP_API_KEY", ".ssh/id_", ".gnupg", ".aws/credentials", ".git-credentials", "huggingface/token", ".pi/agent/auth.json", "searxng/settings.yml"];

function abs(p: string, cwd: string): string {
	return resolve(cwd, p.replace(/^~(?=\/|$)/, HOME));
}
const isSecret = (p: string) => SECRETS.some((s) => (s.endsWith("/") ? p.startsWith(s) : p === s));

export default function (pi: ExtensionAPI) {
	pi.on("tool_call", async (event, ctx) => {
		const input = event.input as Record<string, any>;

		if (event.toolName === "bash") {
			const cmd = String(input.command ?? "");
			if (SECRET_WORDS.some((w) => cmd.includes(w)))
				return { block: true, reason: "guard: command touches a secret file or key; ask the user to do this themselves" };
			const hit = RISKY.find(([re]) => re.test(cmd));
			if (!hit) return undefined;
			if (!ctx.hasUI) return { block: true, reason: `guard: ${hit[1]} needs confirmation (no UI)` };
			const ok = await ctx.ui.confirm(`Risky command (${hit[1]})`, cmd);
			return ok ? undefined : { block: true, reason: `guard: user declined (${hit[1]})` };
		}

		const raw = input.path ?? input.file_path ?? input.filePath;
		if (typeof raw !== "string") return undefined;
		const p = abs(raw, ctx.cwd);
		if (isSecret(p)) return { block: true, reason: `guard: ${raw} holds secrets` };
		if ((event.toolName === "write" || event.toolName === "edit") && /(^|\/)(\.git|node_modules)\//.test(p))
			return { block: true, reason: `guard: ${raw} is inside .git/ or node_modules/` };
		return undefined;
	});
}
