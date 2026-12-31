"""record.py start|stop: called by the Claude Code hooks and the Pi extension, with a JSON object on standard input.

start: remember the state of every project before the model works.
stop:  compare, and write one journal entry per project the model changed. No change, no entry.

Input: session_id, cwd; for stop also agent, model and summary (Pi), or transcript_path and last_assistant_message (Claude Code).
A project only counts when this reply worked on it (its path is in a tool call, or it is the working folder), so
changes that a person or another program makes elsewhere at the same time are not credited to the model.
Never fails loudly: a memory problem must not disturb the session.
"""

import json
import re
import subprocess
import sys
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import journal as J  # noqa: E402

PROJECT = re.compile(r"(?:~|\$HOME|\$\{HOME\}|" + re.escape(str(Path.home())) + r")/Projects/([A-Za-z0-9._-]+)")


def git(repo: Path, *a: str) -> str:
    # A model can edit its project's .git/config, and git starts programs named there (fsmonitor, filters).
    # So git runs without network, sees only this project, and cannot write.
    box = ["bwrap", "--ro-bind", "/usr", "/usr", "--symlink", "usr/bin", "/bin", "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib", "/lib64",
           "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp", "--ro-bind", str(repo), str(repo), "--unshare-all", "--die-with-parent",
           "--new-session", "--clearenv", "--setenv", "PATH", "/usr/bin", "--setenv", "HOME", "/tmp"]
    r = subprocess.run([*box, "git", "--no-optional-locks", "-c", "core.fsmonitor=false", "-C", str(repo), *a],
                       capture_output=True, text=True, timeout=10)
    return r.stdout if r.returncode == 0 else ""


def state(repo: Path) -> dict:
    files, parts = {}, iter(git(repo, "status", "--porcelain", "-z", "-uall").split("\0"))
    for p in parts:
        if len(p) < 4:
            continue
        if p[0] in "RC":
            next(parts, None)                 # the old name of a renamed file
        try:
            s = (repo / p[3:]).stat()
            files[p[3:]] = [s.st_mtime_ns, s.st_size]
        except OSError:
            files[p[3:]] = None
    return {"head": git(repo, "rev-parse", "HEAD").strip(), "files": files}


def all_states() -> dict:
    return {d.name: state(d) for d in sorted(J.ROOT.iterdir()) if (d / ".git").exists()}


def changes(repo: Path, old: dict, new: dict) -> tuple[list[str], list[str]]:
    files = {f for f, v in new["files"].items() if old["files"].get(f, 0) != v}
    commits = []
    if old["head"] != new["head"] and new["head"]:
        span = f"{old['head']}..{new['head']}" if old["head"] else new["head"]
        commits = git(repo, "log", "--format=%h %s", "-30", span).splitlines()
        files |= set(git(repo, "diff", "--name-only", old["head"], new["head"]).splitlines()) if old["head"] else set()
    else:                                     # a change that was undone
        files |= {f for f in old["files"] if f not in new["files"]}
    return sorted(files), commits


def read_claude(path: str) -> tuple[str, str, list[str]]:
    """Model, text of the tool calls, and directly edited files since the last thing the user typed."""
    model, calls, edited = "claude", [], []
    try:
        lines = Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return model, "", []
    for line in reversed(lines):
        try:
            d = json.loads(line)
        except ValueError:
            continue
        msg = d.get("message") or {}
        content = msg.get("content")
        if d.get("type") == "assistant":
            if model == "claude" and str(msg.get("model", "")).startswith("claude-"):
                model = msg["model"]
            for b in content if isinstance(content, list) else []:
                if b.get("type") == "tool_use":
                    inp = b.get("input") or {}
                    calls.append(json.dumps(inp, ensure_ascii=False))
                    if b.get("name") in ("Edit", "Write", "NotebookEdit"):
                        edited.append(inp.get("file_path") or inp.get("notebook_path") or "")
        elif d.get("type") == "user" and not d.get("isMeta") and (
                isinstance(content, str) or not any(b.get("type") == "tool_result" for b in content or [])):
            break
    return model, "\n".join(calls), edited


def main() -> None:
    mode, d = sys.argv[1], json.load(sys.stdin)
    session = d.get("session_id") or "unknown"
    if mode == "start":
        J.save_snapshot(session, all_states())
        return
    new, old = all_states(), J.load_snapshot(session)
    J.save_snapshot(session, new)
    if d.get("transcript_path"):
        agent, (model, calls, edited) = "claude-code", read_claude(d["transcript_path"])
        summary = d.get("last_assistant_message") or ""
    else:
        agent, model, calls = d.get("agent", "pi"), d.get("model", "unknown"), d.get("calls", "")
        edited, summary = d.get("edited", []), d.get("summary", "")
    cwd = Path(d.get("cwd") or "/")
    worked = set(PROJECT.findall(calls))
    if cwd.is_relative_to(J.ROOT) and cwd != J.ROOT:
        worked.add(cwd.relative_to(J.ROOT).parts[0])
    found: dict[str, tuple[set, list]] = {}
    for name in worked & new.keys():
        files, commits = changes(J.ROOT / name, (old or {}).get(name, new[name]), new[name])
        if files or commits:
            found[name] = (set(files), commits)
    for f in edited:                          # folders without git: only what the edit tools report
        p = (cwd / Path(f).expanduser()) if f else J.ROOT
        if p.is_relative_to(J.ROOT) and p.parent != J.ROOT and p != J.ROOT:
            name, rel = p.relative_to(J.ROOT).parts[0], "/".join(p.relative_to(J.ROOT).parts[1:])
            if name not in new:
                found.setdefault(name, (set(), []))[0].add(rel)
    for name, (files, commits) in found.items():
        J.add(name, agent, model, summary or "(no summary)", sorted(files), commits, session)


if __name__ == "__main__":
    try:
        main()
    except Exception:  # noqa: BLE001
        try:
            with open(J.DB.parent / "record-errors.log", "a") as f:
                f.write(traceback.format_exc() + "\n")
        except OSError:
            pass
