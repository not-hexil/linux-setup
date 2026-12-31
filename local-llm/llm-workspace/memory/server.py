"""Shared project memory for Claude Code and the Pi models: an MCP server on 127.0.0.1, and the worker that feeds the graph.

Journal (journal.py): what was changed, when, by which model. Written at once by the hooks.
Graph (Graphiti on FalkorDB, one graph per project): facts drawn from the journal by a local model. The worker does this
only when no other model needs the GPU. Create services/memory/pause to stop it.
"""

import asyncio
import contextlib
import json
import logging
import os
import sys
from datetime import datetime
from pathlib import Path

os.environ["GRAPHITI_TELEMETRY_ENABLED"] = "false"
os.environ.setdefault("SEMAPHORE_LIMIT", "1")          # one local model, one request at a time

import httpx  # noqa: E402
from graphiti_core import Graphiti  # noqa: E402
from graphiti_core.cross_encoder.client import CrossEncoderClient  # noqa: E402
from graphiti_core.driver.falkordb_driver import FalkorDriver  # noqa: E402
from graphiti_core.embedder.openai import OpenAIEmbedder, OpenAIEmbedderConfig  # noqa: E402
from graphiti_core.llm_client import LLMRuntime, LLMTransport  # noqa: E402
from graphiti_core.llm_client.config import LLMConfig  # noqa: E402
from graphiti_core.llm_client.openai_generic_client import OpenAIGenericClient  # noqa: E402
from graphiti_core.nodes import EpisodeType  # noqa: E402
from mcp.server.mcpserver import MCPServer  # noqa: E402
from openai import AsyncOpenAI  # noqa: E402
from pydantic import BaseModel  # noqa: E402

import journal as J  # noqa: E402

SWAP = os.environ.get("LLAMA_SWAP_URL", "http://127.0.0.1:8080")
KEY = os.environ["LLAMA_SWAP_API_KEY"]
MODEL = os.environ.get("MEMORY_MODEL", "qwen4-35b-a3b")   # Gemma 4 12B marked new decisions as outdated in our test
PORT = int(os.environ.get("MEMORY_PORT", "8098"))
PAUSE = J.DB.parent / "pause"
IDLE_S = int(os.environ.get("MEMORY_IDLE_S", "300"))   # another loaded model must be unused this long before it is swapped out
FREE_S = 60                                            # an empty GPU must stay empty this long (benchmarks load their own engine)
FREE_MIB = 2500
MAX_ATTEMPTS = 3

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s", stream=sys.stderr)
for n in ("httpx", "openai", "graphiti_core"):
    logging.getLogger(n).setLevel(logging.ERROR)
log = logging.getLogger("memory")


class Component(BaseModel):
    """A part of a project: a file, script, module, service, configuration or document."""


class Tool(BaseModel):
    """Software, a library, an engine, an AI model or a machine that a project uses."""


class Decision(BaseModel):
    """A choice that was made about a project, with its reason when one is given."""


class Problem(BaseModel):
    """A bug, fault, limit or risk that was found."""


class Result(BaseModel):
    """A measured outcome: a test result, a benchmark score or a speed."""


ENTITY_TYPES = {c.__name__: c for c in (Component, Tool, Decision, Problem, Result)}
INSTRUCTIONS = (
    "The text is a work log entry of a software project, written by an AI model. Extract lasting facts: what was changed and why, "
    "decisions with their reasons, constraints, problems and their fixes, measured results. Keep names, file paths, versions and numbers "
    "exactly as written. Do not extract greetings, questions to the user, plans that were not carried out, or the date and author line "
    "as entities.")


class NoRerank(CrossEncoderClient):
    """Search uses rank fusion, so no reranking model is needed."""

    async def rank(self, query: str, passages: list[str]) -> list[tuple[str, float]]:
        return [(p, 1.0 / (i + 1)) for i, p in enumerate(passages)]


def limit_lists(schema: object) -> None:
    """Bound the lists in an answer schema. Qwen4 once filled `episode_indices` with 0, 1, 2, ... until its output ran out;
    entries are sent one at a time, so the only valid index is 0."""
    if isinstance(schema, dict):
        for name, sub in (schema.get("properties") or {}).items():
            if name == "episode_indices":
                sub.clear()
                sub.update({"type": "array", "items": {"type": "integer", "enum": [0]}, "minItems": 1, "maxItems": 1})
            elif isinstance(sub, dict) and sub.get("type") == "array":
                sub.setdefault("maxItems", 40)
        for sub in schema.values():
            limit_lists(sub)
    elif isinstance(schema, list):
        for sub in schema:
            limit_lists(sub)


def llm() -> OpenAIGenericClient:
    client = AsyncOpenAI(api_key=KEY, base_url=f"{SWAP}/v1", timeout=600, max_retries=1)
    create = client.chat.completions.create

    async def without_thinking(**kw):
        limit_lists(kw.get("response_format", {}).get("json_schema", {}).get("schema"))
        return await create(**kw, extra_body={"chat_template_kwargs": {"enable_thinking": False}})

    client.chat.completions.create = without_thinking  # type: ignore[method-assign]
    return OpenAIGenericClient(LLMConfig(api_key=KEY, model=MODEL, base_url=f"{SWAP}/v1", temperature=0.1), client=client, max_tokens=8192)


graph = Graphiti(
    FalkorDriver(host="127.0.0.1", port=6379),
    llm_runtime=LLMRuntime(model=LLMTransport(llm()).model(MODEL)),
    embedder=OpenAIEmbedder(OpenAIEmbedderConfig(api_key=KEY, base_url=f"{SWAP}/v1", embedding_model="embed", embedding_dim=1024)),
    cross_encoder=NoRerank(), max_coroutines=1)
mcp = MCPServer("project-memory")


# ---------------------------------------------------------------- worker

async def gpu() -> tuple[int, int]:
    p = await asyncio.create_subprocess_exec("nvidia-smi", "--query-gpu=memory.used,utilization.gpu", "--format=csv,noheader,nounits",
                                             stdout=asyncio.subprocess.PIPE)
    out, _ = await p.communicate()
    used, util = out.decode().split("\n")[0].split(",")
    return int(used), int(util)


async def loaded(c: httpx.AsyncClient) -> list[str]:
    r = await c.get(f"{SWAP}/running")
    r.raise_for_status()
    return [m["model"] for m in r.json()["running"] if m["model"] != "embed"]


async def feed(row: dict) -> None:
    body = f"{row['summary']}\n\nWritten on {row['ts']} by {row['model']} ({row['agent']}) in project {row['project']}."
    if row["commits"]:
        body += "\nCommits: " + "; ".join(row["commits"])
    if row["files"]:
        body += "\nChanged files: " + ", ".join(row["files"][:25]) + (f" and {len(row['files']) - 25} more" if len(row["files"]) > 25 else "")
    await graph.add_episode(
        name=f"{row['project']} #{row['id']}", episode_body=body, source=EpisodeType.text, source_description=f"{row['agent']}, {row['model']}",
        reference_time=datetime.fromisoformat(row["ts"]), group_id=row["project"], entity_types=ENTITY_TYPES,
        custom_extraction_instructions=INSTRUCTIONS)


def pending() -> dict | None:
    with J.connect() as c:
        r = c.execute("SELECT * FROM entries WHERE state='pending' ORDER BY attempts, id LIMIT 1").fetchone()
    return dict(r) | {"files": json.loads(r["files"]), "commits": json.loads(r["commits"])} if r else None


def mark(i: int, error: str | None) -> None:
    with J.connect() as c:
        c.execute("UPDATE entries SET attempts=attempts+1, error=?, state=CASE WHEN ? IS NULL THEN 'done' "
                  "WHEN attempts+1>=? THEN 'failed' ELSE 'pending' END WHERE id=?", (error, error, MAX_ATTEMPTS, i))


async def worker() -> None:
    quiet_since, last = None, None
    now = asyncio.get_running_loop().time
    async with httpx.AsyncClient(headers={"Authorization": f"Bearer {KEY}"}, timeout=30) as c:
        while True:
            try:
                row = None if PAUSE.exists() else pending()
                if not row:
                    quiet_since = None
                    await asyncio.sleep(15)
                    continue
                models, (used, util) = await loaded(c), await gpu()
                ours = models == [MODEL]
                state = tuple(models)
                # Memory in use without a model in llama-swap: a benchmark engine or a game owns the GPU.
                if (not models and used > FREE_MIB) or util > 10 or state != last:
                    quiet_since = now()
                last = state
                quiet_since = quiet_since or now()
                if now() - quiet_since < (FREE_S if not models or ours else IDLE_S):
                    await asyncio.sleep(5)
                    continue
                first = True
                while row and not PAUSE.exists():
                    if not first and (await loaded(c)) not in ([], [MODEL]):
                        break                          # someone asked for another model: give way
                    first = False
                    try:
                        t = now()
                        await feed(row)
                        mark(row["id"], None)
                        log.info("entry %s (%s) is in the graph, %.0f s", row["id"], row["project"], now() - t)
                    except Exception as e:  # noqa: BLE001
                        mark(row["id"], f"{type(e).__name__}: {e}"[:500])
                        log.error("entry %s failed: %s: %s", row["id"], type(e).__name__, str(e)[:300])
                    row = pending()
                if not ours and (await loaded(c)) == [MODEL]:
                    await c.post(f"{SWAP}/api/models/unload/{MODEL}")
                last = quiet_since = None
            except Exception as e:  # noqa: BLE001
                log.error("worker: %s: %s", type(e).__name__, str(e)[:300])
                await asyncio.sleep(30)


# ---------------------------------------------------------------- tools

def day(d: datetime | None) -> str:
    return d.astimezone().strftime("%Y-%m-%d %H:%M") if d else "?"


def projects() -> list[str]:
    with J.connect() as c:
        return [r[0] for r in c.execute("SELECT DISTINCT project FROM entries WHERE state='done'")]


@mcp.tool()
async def memory_search(query: str, project: str | None = None, limit: int = 12) -> str:
    """Search the shared project memory: decisions, changes, problems, results. Use it before starting work on a project.

    project: folder name under ~/Projects (for example "engines"); leave it out to search every project.
    Facts marked OUTDATED were replaced by newer ones. Memory is a lead, not proof: check the files before relying on it.
    """
    limit = max(1, min(limit, 40))
    known = projects()
    groups = [g for g in ([J.slug(project)] if project else known) if g in known]
    out = []
    if groups:
        res = await graph.search(query, group_ids=groups, limit=limit)
        for e in res.edges:
            old = f" OUTDATED since {day(e.invalid_at)}" if e.invalid_at else ""
            out.append(f"- [{e.group_id}, {day(e.valid_at or e.created_at)}{old}] {e.fact}")
    words = {w for w in query.lower().split() if len(w) > 3}
    fresh = [r for r in J.recent(project, 200) if r["state"] != "done" and any(w in r["summary"].lower() for w in words)][:3]
    if fresh:
        out += ["", "Not in the graph yet:"] + [f"- [{r['project']}, {r['ts'][:16]}, {r['model']}] {r['summary'][:500]}" for r in fresh]
    return "\n".join(out).strip() or "Nothing found."


@mcp.tool()
async def memory_recent(project: str | None = None, limit: int = 8) -> str:
    """List the latest changes that AI models made: time, model, project, files and summary. Leave project out for all projects."""
    rows = J.recent(project, max(1, min(limit, 50)))
    return "\n\n".join(
        f"## {r['ts'][:16]} · {r['project']} · {r['model']} ({r['agent']})\n{r['summary'][:900]}"
        + (f"\nCommits: {'; '.join(r['commits'][:5])}" if r["commits"] else "")
        + (f"\nFiles: {', '.join(r['files'][:12])}" + (f" and {len(r['files']) - 12} more" if len(r["files"]) > 12 else "") if r["files"] else "")
        for r in rows) or "No entries yet."


@mcp.tool()
async def memory_add(project: str, note: str, model: str) -> str:
    """Save a lasting decision, constraint or finding that is not visible in changed files.

    File changes are recorded automatically: do not add them here. If the note replaces an earlier decision, say which one.
    Never include passwords, keys or private data. model: your own model name.
    """
    if not (J.ROOT / project).is_dir():
        return f"ERROR: there is no project folder {J.ROOT / project}"
    return f"Saved as entry {J.add(project, 'note', model, note)}. It reaches the graph when the GPU is idle."


async def main() -> None:
    task = asyncio.create_task(worker())
    try:
        await mcp.run_streamable_http_async(host="127.0.0.1", port=PORT, stateless_http=True)
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task


if __name__ == "__main__":
    asyncio.run(main())
