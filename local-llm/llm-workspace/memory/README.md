# Project memory

One graph memory shared by Claude Code and the local Pi models. Built 2026-12-23.

| Part | What it does |
| --- | --- |
| `record.py` | Called when a reply starts and ends: Claude Code hooks in `~/.claude/settings.json`, Pi extension `~/.pi/agent/extensions/memory.ts`. If the model changed a project, it saves one entry: time, model, project, files, commits, final message |
| `journal.py` | The entries, in `services/memory/journal.db`. Text that looks like a password or key is removed first |
| `server.py` | Service `project-memory`: the MCP server on `http://127.0.0.1:8098/mcp`, and the worker that turns entries into graph facts |
| FalkorDB | Service `falkordb` (Podman). Data in `services/falkordb`, graph viewer at <http://127.0.0.1:3000>. One graph per project |
| `embed` | Qwen3-Embedding 0.6B in llama-swap, on the CPU |

Tools: `memory_search`, `memory_recent`, `memory_add`.

## When the graph is updated

Entries are saved at once. Graph facts need Qwen4 on the GPU, so the worker waits until Qwen4 is loaded or the GPU is empty and has been quiet for 60 s, or another loaded model has not been used for 5 min. It takes 5 to 30 s per entry, depending on its length. It stays away while a benchmark engine or a game holds GPU memory. `touch services/memory/pause` stops it, and removing that file starts it again. Until then `memory_search` finds waiting entries by their words.

## Why Qwen4 and not Gemma

Tested with four dated entries in which LanceDB replaces Qdrant. Qwen4 marked the Qdrant facts as outdated and kept LanceDB. Gemma 4 12B also marked the new LanceDB facts as outdated. Both needed 25 s. This is one small test.

## Limits

- Only projects with git are compared before and after. In other folders only the edit and write tools are seen.
- A reply that only reads files leaves no entry.
- If a person edits the same project while a model is working in it, those files are listed under the model's entry.
- The filter for passwords works on patterns and can miss one. Do not put secrets in messages.
