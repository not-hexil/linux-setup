/**
 * Project scope for Pi and its subagents.
 *
 * Rules
 * - Writable: the current project only (~/Projects/<name>, taken from the start directory),
 *   plus ~/Projects/.agent-cache for package caches and a private /tmp.
 * - Everything outside ~/Projects is read-only. A write/edit there, or a command that needs
 *   to change something there (`host_bash`), needs the user's approval in a dialog that lists
 *   every change. The agent must have read each existing file it wants to change first.
 * - Other projects under ~/Projects can be neither read nor written unless the user allows it:
 *   a dialog (allow once / allow for this session) or `/scope allow <path>`.
 * - Without a UI (print/json mode, subagents) anything that needs approval is blocked.
 *
 * Enforcement
 * - File tools (read, write, edit, grep, find, ls) and the subagent tool's cwd are path-checked
 *   with symlinks resolved.
 * - bash runs inside bubblewrap: / is mounted read-only; $HOME is an empty read-only tmpfs with only
 *   HOME_VISIBLE (toolchains, git config) bound back read-only, the current project (rw), the cache
 *   dir (rw) and allowed extras (ro); /tmp and /run are private (no D-Bus, systemd-resolved,
 *   docker or ssh-agent sockets). Secrets in $HOME are therefore not even readable.
 * - Subagent processes inherit PI_SCOPE_ROOT / PI_SCOPE_EXTRA / PI_SCOPE_NET, so they keep the parent's scope.
 *
 * Network (bash only; /net lan | off)
 * - lan (default): internet yes, localhost and LAN no. bash runs in a pasta network namespace with a
 *   fake 192.0.2.0/24 network, no port forwarding to the host and unreachable routes for private
 *   ranges (sandbox/netjail.sh); IPv4 only. Needs pasta (package passt). Without it, bash has no
 *   network at all (fail closed).
 * - off: no network for bash (bwrap --unshare-net). net_bash runs one command with lan networking
 *   after the user approves it. web_search / web_fetch ask first (blocked without a UI).
 */
import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";
import { createBashToolDefinition } from "@earendil-works/pi-coding-agent";
import { Type } from "typebox";
import { execFileSync, spawn } from "node:child_process";
import { existsSync, mkdirSync, realpathSync } from "node:fs";
import { homedir } from "node:os";
import { basename, dirname, join, relative, resolve, sep } from "node:path";

const HOME = homedir();
const PROJECTS = realpathSync(join(HOME, "Projects"));
const CACHE = join(PROJECTS, ".agent-cache");
/**
 * The only parts of $HOME (outside ~/Projects) that agents can see: toolchains and git config.
 * Everything else in $HOME (browser profiles, chat clients, keyrings, ~/.ssh, ~/.gnupg, shell
 * history, ~/.claude, ~/.pi, app configs...) is hidden from bash and refused to the file tools.
 * /scope allow <path> makes one more path visible (read-only) for the session.
 */
const HOME_VISIBLE = [".cargo/bin", ".rustup", ".local/bin", ".local/share/pnpm", ".local/share/uv",
	".gitconfig", ".config/git", ".config/go", ".bashrc", ".bash_profile"].map((p) => join(HOME, p));
const UID = process.getuid?.() ?? 1000;
const GID = process.getgid?.() ?? 1000;
const SANDBOX = join(HOME, ".pi/agent/sandbox");
type Net = "lan" | "off";
const has = (cmd: string, args: string[]) => { try { execFileSync(cmd, args, { stdio: "ignore" }); return true; } catch { return false; } };
const PASTA_OK = has("pasta", ["--version"]);

/** Absolute path with ~ expanded and symlinks resolved as far as the path exists. */
function real(p: string, cwd: string): string {
	let abs = resolve(cwd, p.replace(/^~(?=\/|$)/, HOME));
	let tail = "";
	while (!existsSync(abs) && dirname(abs) !== abs) {
		tail = join(basename(abs), tail);
		abs = dirname(abs);
	}
	try { abs = realpathSync(abs); } catch { /* keep as is */ }
	return tail ? join(abs, tail) : abs;
}

const within = (p: string, dir: string) => p === dir || p.startsWith(dir.endsWith(sep) ? dir : dir + sep);

/** ~/Projects/<name> for a path inside ~/Projects, ~/Projects itself for that dir, else null. */
function projectOf(p: string): string | null {
	if (p === PROJECTS) return PROJECTS;
	if (!within(p, PROJECTS)) return null;
	const first = relative(PROJECTS, p).split(sep)[0];
	return join(PROJECTS, first);
}

function sq(s: string): string {
	return `'${s.replace(/'/g, `'\\''`)}'`;
}

export default function (pi: ExtensionAPI) {
	// Inherited from a parent Pi (subagents) or taken from where Pi starts.
	const start = real(process.cwd(), "/");
	const root: string | null = process.env.PI_SCOPE_ROOT !== undefined
		? (process.env.PI_SCOPE_ROOT || null)
		: projectOf(start);
	process.env.PI_SCOPE_ROOT = root ?? "";
	const extra = new Set<string>((process.env.PI_SCOPE_EXTRA ?? "").split(":").filter(Boolean));
	const once = new Set<string>();   // paths allowed for a single call
	const readFiles = new Set<string>();
	let net: Net = process.env.PI_SCOPE_NET === "off" ? "off" : "lan";
	const syncEnv = () => { process.env.PI_SCOPE_EXTRA = [...extra].join(":"); process.env.PI_SCOPE_NET = net; };
	syncEnv();
	const netLabel = () => net === "off" ? "net off" : PASTA_OK ? "net: internet only" : "net off (install passt)";
	mkdirSync(CACHE, { recursive: true });

	const inScope = (p: string) => (root !== null && within(p, root)) || within(p, CACHE);
	const allowedExtra = (p: string) => [...extra].some((d) => within(p, d));
	const otherProject = (p: string) => within(p, PROJECTS) && !inScope(p);

	async function askOtherProject(p: string, what: string, ctx: ExtensionContext): Promise<string | undefined> {
		const proj = projectOf(p) ?? p;
		if (allowedExtra(p) || once.has(p)) { once.delete(p); return undefined; }
		if (!ctx.hasUI) return `scope: ${p} is in another project (${proj}); the user has not allowed it. Ask the user to run /scope allow ${proj}.`;
		const choice = await ctx.ui.select(
			`${what} outside the current project?\n\n  ${p}\n\nCurrent project: ${root ?? "(none)"}`,
			["Deny", "Allow once", `Allow ${proj} (read-only) for this session`],
		);
		if (choice === "Allow once") return undefined;
		if (choice?.startsWith("Allow ")) { extra.add(proj); syncEnv(); return undefined; }
		return `scope: user denied access to ${p}. Stay inside ${root ?? "the current project"}.`;
	}

	function unreadFiles(paths: string[], cwd: string): string[] {
		return paths.map((p) => real(p, cwd)).filter((p) => existsSync(p) && !readFiles.has(p) && !p.endsWith(sep));
	}

	async function approveOutside(title: string, body: string, ctx: ExtensionContext): Promise<boolean> {
		if (!ctx.hasUI) return false;
		return ctx.ui.confirm(title, body);
	}

	// ---- path checks for the file tools and subagent cwd ----
	pi.on("tool_call", async (event, ctx) => {
		const input = event.input as Record<string, any>;
		const tool = event.toolName;

		if (net === "off" && (tool === "web_search" || tool === "web_fetch")) {
			if (!ctx.hasUI) return { block: true, reason: "scope: networking is off for this session (/net off); web tools need the user's approval" };
			const what = tool === "web_search" ? `search: ${input.query}` : `fetch: ${input.url}`;
			const ok = await ctx.ui.confirm("Networking is off. Allow this web request?", what);
			return ok ? undefined : { block: true, reason: "scope: user declined the web request (networking is off)" };
		}

		if (tool === "subagent") {
			const cwds = [input.cwd, ...(input.tasks ?? []).map((t: any) => t.cwd), ...(input.chain ?? []).map((t: any) => t.cwd)]
				.filter((c): c is string => typeof c === "string");
			for (const c of cwds) {
				const p = real(c, ctx.cwd);
				if (inScope(p)) continue;
				const why = within(p, PROJECTS) ? await askOtherProject(p, "Run a subagent", ctx)
					: `scope: subagents must run inside ${root ?? "the current project"}, not ${p}`;
				if (why) return { block: true, reason: why };
			}
			return undefined;
		}

		if (!["read", "write", "edit", "grep", "find", "ls"].includes(tool)) return undefined;
		const raw = typeof input.path === "string" ? input.path : ".";
		const p = real(raw, ctx.cwd);
		const writing = tool === "write" || tool === "edit";

		if (inScope(p)) return undefined;

		if (otherProject(p)) {
			if (writing) {
				const ok = await approveOutside("Write to another project?", `${tool} ${p}\n\n${preview(tool, input)}`, ctx);
				return ok ? undefined : { block: true, reason: `scope: writing to another project (${p}) needs the user's approval${ctx.hasUI ? "; the user declined" : " (no UI)"}` };
			}
			const why = await askOtherProject(p, tool === "read" ? "Read" : `${tool}`, ctx);
			return why ? { block: true, reason: why } : undefined;
		}

		// Hidden parts of $HOME: refused to every tool unless the user allowed the path.
		if (within(p, HOME) && !HOME_VISIBLE.some((v) => within(p, v)) && !allowedExtra(p))
			return { block: true, reason: `scope: ${p} is hidden from agents (private part of $HOME). If it is really needed, ask the user to run /scope allow ${p}` };

		// Outside ~/Projects: reading is fine, writing needs approval with the change shown.
		if (!writing) return undefined;
		if (existsSync(p) && !readFiles.has(p))
			return { block: true, reason: `scope: ${p} is outside ~/Projects. Read it first, then the user is asked to approve the change.` };
		const ok = await approveOutside(`Change outside ~/Projects`, `${tool} ${p}\n\n${preview(tool, input)}`, ctx);
		return ok ? undefined : { block: true, reason: `scope: change to ${p} needs the user's approval${ctx.hasUI ? "; the user declined" : " (no UI)"}` };
	});

	pi.on("tool_result", async (event, ctx) => {
		if (event.toolName === "read" && !event.isError) {
			const raw = (event.input as any)?.path;
			if (typeof raw === "string") readFiles.add(real(raw, ctx.cwd));
		}
	});

	// ---- bash in a bubblewrap sandbox ----
	function bwrapArgs(cwd: string, mode: Net): string[] {
		const a = ["--ro-bind", "/", "/", "--dev-bind", "/dev", "/dev", "--proc", "/proc", "--tmpfs", "/tmp",
			"--tmpfs", "/run", "--tmpfs", HOME];
		for (const v of HOME_VISIBLE) if (existsSync(v)) a.push("--ro-bind", v, v);
		a.push("--bind", CACHE, CACHE);
		if (root) a.push("--bind", root, root);
		for (const d of extra) if (existsSync(d) && !(root && within(d, root))) a.push("--ro-bind", d, d);
		a.push("--remount-ro", HOME);
		const visible = (c: string) => inScope(c) || allowedExtra(c) || (!within(c, HOME)) || HOME_VISIBLE.some((v) => within(c, v));
		const dir = visible(cwd) ? cwd : (root ?? "/");
		a.push("--chdir", dir, "--die-with-parent", "--new-session", "--unsetenv", "PI_SANDBOX_CMD");
		if (mode === "lan" && PASTA_OK) {
			// pasta made us root of a new user namespace; map back to the real uid inside the sandbox.
			a.push("--unshare-user", "--uid", String(UID), "--gid", String(GID),
				"--ro-bind", join(SANDBOX, "resolv.conf"), "/etc/resolv.conf");
		} else {
			a.push("--unshare-net");
		}
		return a;
	}

	const cacheEnv = {
		XDG_CACHE_HOME: join(CACHE, "xdg"),
		npm_config_cache: join(CACHE, "npm"),
		pnpm_config_store_dir: join(CACHE, "pnpm-store"),
		UV_CACHE_DIR: join(CACHE, "uv"),
		PIP_CACHE_DIR: join(CACHE, "pip"),
		GOCACHE: join(CACHE, "go-build"),
		GOMODCACHE: join(CACHE, "go-mod"),
		CARGO_HOME: join(CACHE, "cargo"),
		GRADLE_USER_HOME: join(CACHE, "gradle"),
		PI_SANDBOX: "bwrap",
	};

	let bwrapOk = true;
	try { execFileSync("bwrap", ["--ro-bind", "/", "/", "true"], { stdio: "ignore" }); } catch { bwrapOk = false; }

	const PASTA = ["pasta", "--config-net", "--quiet", "--ipv4-only", "-a", "192.0.2.2", "-n", "24", "-g", "192.0.2.1",
		"--no-map-gw", "--dns-forward", "192.0.2.53", "-t", "none", "-u", "none", "-T", "none", "-U", "none",
		"--", join(SANDBOX, "netjail.sh")];

	const makeBash = (force?: Net) => createBashToolDefinition(process.cwd(), {
		spawnHook: ({ command, cwd, env }) => {
			if (!bwrapOk) throw new Error("scope: bubblewrap is not usable, so bash is disabled");
			const mode = force ?? net;
			const wrap = mode === "lan" && PASTA_OK ? PASTA.map(sq).join(" ") + " " : "";
			const args = bwrapArgs(real(cwd, "/"), mode).map(sq).join(" ");
			return {
				command: `exec ${wrap}bwrap ${args} -- /bin/bash -c "$PI_SANDBOX_CMD"`,
				cwd,
				env: { ...env, ...cacheEnv, PI_SANDBOX_CMD: command },
			};
		},
	});
	const bashDef = makeBash();
	const onlineBash = makeBash("lan");
	pi.registerTool({
		...bashDef,
		description: `${bashDef.description}\n\nSandboxed: only the current project (${root ?? "none"}), /tmp (private, per command) and ~/Projects/.agent-cache are writable; the rest of the filesystem is read-only and other projects are hidden. Network: internet only (no localhost or LAN), or none when the user turned it off; then use net_bash for a command that needs the internet. For a change outside the project, use host_bash.`,
	});

	pi.registerTool({
		name: "net_bash",
		label: "Bash with internet (needs approval)",
		description: "Run one sandboxed command with internet access (no localhost or LAN) when the user has turned bash networking off (/net off). Same filesystem sandbox as bash. The user approves each call.",
		promptSnippet: "net_bash: one sandboxed command with internet, user-approved (only when bash networking is off)",
		parameters: Type.Object({
			command: Type.String({ description: "Exact shell command" }),
			reason: Type.String({ description: "Why it needs the network (hosts it will contact)" }),
			timeout: Type.Optional(Type.Number({ description: "Timeout in seconds" })),
		}),
		async execute(id, p, signal, onUpdate, ctx) {
			if (net === "lan") return bashDef.execute(id, { command: p.command, timeout: p.timeout } as any, signal, onUpdate, ctx);
			if (!PASTA_OK) throw new Error("net_bash needs pasta (package passt), which is not installed. Ask the user to install it.");
			if (!ctx.hasUI) throw new Error("net_bash needs the user's approval, and there is no UI here.");
			if (!(await ctx.ui.confirm("Allow internet for this command?", `Reason: ${p.reason}\n\nCommand:\n  ${p.command}\n\n(Filesystem sandbox stays on; localhost and LAN stay blocked.)`)))
				throw new Error("The user declined network access for this command.");
			return onlineBash.execute(id, { command: p.command, timeout: p.timeout } as any, signal, onUpdate, ctx);
		},
	});

	// ---- approved commands outside the sandbox ----
	pi.registerTool({
		name: "host_bash",
		label: "Host bash (needs approval)",
		description: "Run a command outside the sandbox, for changes outside the current project. The user must approve it in a dialog. Read every existing file you will change first and list each change. Never use host_bash for work inside the project.",
		promptSnippet: "host_bash: run an approved command outside the sandbox (changes outside the project)",
		promptGuidelines: [
			"Use host_bash only when a change outside the current project is needed. Before calling it, read the relevant files, then list every file or setting it will change in host_bash's changes field.",
			"Do not read or search other projects under ~/Projects unless the user asked you to; stay inside the current project.",
		],
		parameters: Type.Object({
			command: Type.String({ description: "Exact shell command" }),
			reason: Type.String({ description: "Why the change is needed" }),
			changes: Type.Array(Type.Object({
				path: Type.String({ description: "File, directory or setting that changes" }),
				change: Type.String({ description: "What changes, specifically" }),
			}), { minItems: 1 }),
			files_read: Type.Array(Type.String(), { description: "Files you read to prepare this change" }),
		}),
		async execute(_id, p, signal, onUpdate, ctx) {
			const unread = unreadFiles(p.changes.map((c) => c.path), ctx.cwd);
			if (unread.length) throw new Error(`Read these files first (read tool), then ask again: ${unread.join(", ")}`);
			if (/llama-swap\/env|LLAMA_SWAP_API_KEY|\.ssh\/id_|\.gnupg|\.aws\/credentials|\.git-credentials|huggingface\/token|\.pi\/agent\/auth\.json/.test(p.command))
				throw new Error("host_bash: command touches a secret; the user must do this themselves");
			const body = [
				`Reason: ${p.reason}`, "",
				"Changes:", ...p.changes.map((c) => `  - ${c.path}: ${c.change}`), "",
				`Files read: ${p.files_read.join(", ") || "(none)"}`, "",
				"Command:", `  ${p.command}`,
			].join("\n");
			if (!ctx.hasUI) throw new Error("host_bash needs the user's approval, and there is no UI here. Report the planned changes instead.");
			if (!(await ctx.ui.confirm("Approve change outside the project?", body))) throw new Error("The user declined this change.");
			onUpdate?.({ content: [{ type: "text", text: `$ ${p.command}` }], details: {} });
			const out = await new Promise<{ code: number | null; text: string }>((res) => {
				const proc = spawn("/bin/bash", ["-c", p.command], { cwd: ctx.cwd, stdio: ["ignore", "pipe", "pipe"], signal });
				let text = "";
				proc.stdout.on("data", (d) => { text += d; });
				proc.stderr.on("data", (d) => { text += d; });
				proc.on("close", (code) => res({ code, text }));
				proc.on("error", (e) => res({ code: -1, text: String(e) }));
			});
			const tail = out.text.length > 30000 ? "…" + out.text.slice(-30000) : out.text;
			return { content: [{ type: "text", text: `exit ${out.code}\n${tail}` }], details: { code: out.code } };
		},
	});

	// ---- /scope ----
	pi.registerCommand("scope", {
		description: "Project scope: show | allow <path> | revoke <path>",
		handler: async (args, ctx) => {
			const [cmd = "show", ...rest] = args.trim().split(/\s+/).filter(Boolean);
			const target = rest.join(" ");
			if (cmd === "allow" && target) {
				const p = real(target, ctx.cwd);
				extra.add(within(p, PROJECTS) ? (projectOf(p) ?? p) : p);
				syncEnv();
			} else if (cmd === "revoke" && target) {
				const p = real(target, ctx.cwd);
				extra.delete(p); extra.delete(projectOf(p) ?? p);
				syncEnv();
			}
			ctx.ui.notify(`project (rw): ${root ?? "none"}\nallowed read-only: ${[...extra].join(", ") || "none"}\nbash sandbox: ${bwrapOk ? "bwrap" : "UNAVAILABLE (bash disabled)"}\n${netLabel()}`, "info");
		},
	});

	const status = (ctx: ExtensionContext) => {
		if (ctx.hasUI) ctx.ui.setStatus("scope", `scope: ${root ? relative(PROJECTS, root) || "~/Projects" : "none (read-only)"} · ${netLabel()}`);
	};

	pi.registerCommand("net", {
		description: "bash networking: show | lan (internet, no localhost/LAN) | off",
		getArgumentCompletions: (prefix) => {
			const items = ["lan", "off", "show"].filter((s) => s.startsWith(prefix)).map((s) => ({ value: s, label: s }));
			return items.length ? items : null;
		},
		handler: async (args, ctx) => {
			const a = args.trim();
			if (a === "lan" || a === "off") { net = a; syncEnv(); }
			status(ctx);
			ctx.ui.notify(`${netLabel()}${net === "lan" && !PASTA_OK ? "\npasta not found: bash has no network until you install it (sudo pacman -S passt)" : ""}`, net === "lan" && !PASTA_OK ? "warning" : "info");
		},
	});

	pi.on("session_start", async (_e, ctx) => {
		status(ctx);
		if (ctx.hasUI && net === "lan" && !PASTA_OK)
			ctx.ui.notify("scope: pasta (package passt) is missing, so bash has no network. Install: sudo pacman -S passt", "warning");
	});
}

function preview(tool: string, input: Record<string, any>): string {
	if (tool === "write") {
		const c = String(input.content ?? "");
		const lines = c.split("\n");
		return `New content (${lines.length} lines):\n${lines.slice(0, 60).join("\n")}${lines.length > 60 ? "\n…" : ""}`;
	}
	const edits = Array.isArray(input.edits) ? input.edits : [input];
	return edits.slice(0, 10).map((e: any, i: number) =>
		`Edit ${i + 1}:\n--- old\n${String(e.oldText ?? "").slice(0, 1500)}\n+++ new\n${String(e.newText ?? "").slice(0, 1500)}`).join("\n\n");
}
