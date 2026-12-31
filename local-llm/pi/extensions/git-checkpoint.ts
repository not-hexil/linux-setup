/**
 * Git Checkpoint Extension
 *
 * Creates git stash checkpoints at each turn so /fork can restore code state.
 * When forking, offers to restore code to that point in history.
 *
 * Copied from the Pi 1.10 examples. Changed: git runs in bubblewrap. A model can edit its project's git
 * settings, and git starts programs named there (filters, fsmonitor, hooks), so git gets no network
 * and can only see and change the current project.
 */

import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { existsSync, realpathSync } from "node:fs";
import { homedir } from "node:os";
import { join, relative, sep } from "node:path";

const HOME = homedir();
const PROJECTS = realpathSync(join(HOME, "Projects"));

/** bwrap arguments that run git in cwd, or null outside a project (agents cannot change files there). */
function boxed(cwd: string, args: string[]): string[] | null {
	const dir = realpathSync(cwd);
	const first = relative(PROJECTS, dir).split(sep)[0];
	if (!first || first === "..") return null;
	const project = join(PROJECTS, first);
	const config = [".gitconfig", ".config/git"].map((p) => join(HOME, p)).filter((p) => existsSync(p));
	return ["--ro-bind", "/usr", "/usr", "--symlink", "usr/bin", "/bin", "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib", "/lib64",
		"--ro-bind", "/etc/passwd", "/etc/passwd", "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp",
		...config.flatMap((p) => ["--ro-bind", p, p]), "--bind", project, project,
		"--unshare-all", "--die-with-parent", "--new-session", "--clearenv", "--setenv", "PATH", "/usr/bin", "--setenv", "HOME", HOME,
		"--chdir", dir, "git", "-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null", ...args];
}

export default function (pi: ExtensionAPI) {
	const checkpoints = new Map<string, string>();
	let currentEntryId: string | undefined;

	// Track the current entry ID when user messages are saved
	pi.on("tool_result", async (_event, ctx) => {
		const leaf = ctx.sessionManager.getLeafEntry();
		if (leaf) currentEntryId = leaf.id;
	});

	pi.on("turn_start", async (_event, ctx) => {
		// Create a git stash entry before LLM makes changes
		const args = boxed(ctx.cwd, ["stash", "create"]);
		if (!args) return;
		const { stdout } = await pi.exec("bwrap", args);
		const ref = stdout.trim();
		if (ref && currentEntryId) {
			checkpoints.set(currentEntryId, ref);
		}
	});

	pi.on("session_before_fork", async (event, ctx) => {
		const ref = checkpoints.get(event.entryId);
		if (!ref) return;

		if (!ctx.hasUI) {
			// In non-interactive mode, don't restore automatically
			return;
		}

		const choice = await ctx.ui.select("Restore code state?", [
			"Yes, restore code to that point",
			"No, keep current code",
		]);

		if (choice?.startsWith("Yes")) {
			const args = boxed(ctx.cwd, ["stash", "apply", ref]);
			const { code } = args ? await pi.exec("bwrap", args) : { code: 1 };
			if (code === 0) ctx.ui.notify("Code restored to checkpoint", "info");
			else ctx.ui.notify("Could not restore the checkpoint", "error");
		}
	});

	pi.on("agent_settled", async () => {
		// Clear checkpoints after the full agent run completes
		checkpoints.clear();
	});
}
