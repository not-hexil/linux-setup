# Local AI stack

llama-swap serves one model at a time on `127.0.0.1:8080` and swaps on demand. Qwen4 and Inkling run on Basalt,
Gemma and the embedding model on llama.cpp. Pi, Claude Code and the project memory use it.
Everything runs on your own machine; the model downloads are public.

| Folder | Goes to | What it is |
| --- | --- | --- |
| `llama-swap/` | `~/.config/llama-swap/` | models, roles and launch flags |
| `engines/scripts/` | `~/Projects/engines/scripts/` | start Basalt in a sandbox (`live.sh`), wait for free GPU memory |
| `systemd/`, `containers/` | `~/.config/` | user services: llama-swap, Basalt, SearXNG, project memory, FalkorDB |
| `llm-workspace/mcp/` | `~/Projects/llm-workspace/mcp/` | MCP bridge for Claude Code (`ask_local`, `ask_panel`, ...) |
| `llm-workspace/memory/` | `~/Projects/llm-workspace/memory/` | project memory server and recorder |
| `searxng/` | `~/.config/searxng/` | local search for Pi |
| `pi/` | `~/.pi/agent/` | Pi models, agents, prompts, extensions, sandbox |
| `fish/` | `~/.config/fish/conf.d/` | exports the llama-swap key |

## Requirements

- NVIDIA RTX 50 series card with 16 GB of VRAM, driver 580 or newer
- 48 GB of RAM: Qwen4 keeps most of its weights there
- about 65 GB of free disk space, or 115 GB with the fallback models

The settings are tuned for an RTX 5070 Ti, a Ryzen 7 9700X and 48 GB of RAM. On other hardware, change the models,
`--threads`, `--n-cpu-moe`, `-ot` and `-fitt` in `llama-swap/config.yaml`, and `MemoryMax`/`MemoryHigh` in the systemd units.

## Install

The installer of this repo does not touch any of this: you set it up by hand with the steps below.

The paths are fixed: the configs expect everything in the folders below. Run the steps in this order,
in `bash`: this setup's terminal opens fish, so type `bash` first.

### 1. Packages and configs

From the root of this repo. If you already use one of these programs, back up its config first: `cp` overwrites it.

```bash
sudo pacman -S --needed cuda cmake ninja git uv bubblewrap socat podman passt nodejs npm pnpm

mkdir -p ~/.config/fish/conf.d ~/.pi/agent ~/Projects/{engines,models} ~/Projects/llm-workspace/services/{falkordb,memory}
cp -r local-llm/{llama-swap,searxng,containers,systemd} ~/.config/
cp local-llm/fish/llama-swap.fish ~/.config/fish/conf.d/
cp -r local-llm/pi/. ~/.pi/agent/
cp -r local-llm/engines/. ~/Projects/engines/
cp -r local-llm/llm-workspace/. ~/Projects/llm-workspace/
```

Then create your own keys for llama-swap and SearXNG:

```bash
(umask 077; echo "LLAMA_SWAP_API_KEY=$(openssl rand -hex 32)" > ~/.config/llama-swap/env)
sed -i "s/@SEARXNG_SECRET@/$(openssl rand -hex 32)/" ~/.config/searxng/settings.yml
chmod 600 ~/.config/searxng/settings.yml
```

### 2. llama.cpp

```bash
git clone https://github.com/ggml-org/llama.cpp.git ~/Projects/llm-workspace/src/llama.cpp
cd ~/Projects/llm-workspace/src/llama.cpp
git checkout 77d428cd1
cmake -B build -G Ninja -DCMAKE_BUILD_TYPE=Release -DGGML_CUDA=ON -DGGML_NATIVE=ON \
  -DLLAMA_BUILD_UI=OFF -DLLAMA_BUILD_MTMD=OFF
cmake --build build --target llama-server
```

If CMake cannot find CUDA, log in again so that `/opt/cuda/bin` is in your `PATH`.

### 3. llama-swap

```bash
mkdir -p ~/.local/bin
curl -fL https://github.com/mostlygeek/llama-swap/releases/download/v284/llama-swap_284_linux_amd64.tar.gz |
  tar -xz -C ~/.local/bin llama-swap
```

### 4. Basalt

```bash
cd ~/Projects/engines
curl -fLO https://github.com/jesdga95/basalt/releases/download/v0.10.0/basalt-v0.10.0-linux-x64.tar.gz
echo "9770620da927d1cb6e6d3e0a5235f04f3cd12d49457ae837060ded0833251392  basalt-v0.10.0-linux-x64.tar.gz" | sha256sum -c
tar -xzf basalt-v0.10.0-linux-x64.tar.gz
mv basalt-v0.10.0-linux-x64 basalt
cd basalt && uv sync && bin/basalt doctor
```

`doctor` checks the driver, the GPU and the Python environment, and names a fix for each problem.

### 5. Models

```bash
hf() { uvx --from huggingface-hub hf "$@"; }
M=~/Projects/models

# Basalt: 34 GB and 20 GB
hf download jesdga/Qwen4-35B-A3B-Basalt Qwen4-35B-A3B-NVFP4.basalt --local-dir $M
hf download jesdga/Inkling-2-Mini-Basalt Inkling-2-Mini-NVFP4-MX8.basalt --local-dir $M

# Embeddings for the project memory: 0.6 GB
hf download Qwen/Qwen3-Embedding-0.6B-GGUF Qwen3-Embedding-0.6B-Q8_0.gguf --local-dir $M/manual/embed

# llama.cpp runs with --offline and finds its models through this cache layout.
gguf() {   # gguf REPO REVISION FILE...
  local dir=$M/models--${1/\//--}
  hf download "$1" "${@:3}" --revision "$2" --cache-dir $M
  mkdir -p "$dir/refs" && printf %s "$2" >"$dir/refs/main"
}

# Gemma with its vision and drafter files: 8 GB
gguf unsloth/gemma-4-12b-it-GGUF fc034cfff751157913579611efad8462ac1be606 \
  gemma-4-12b-it-UD-Q4_K_XL.gguf mmproj-BF16.gguf mtp-gemma-4-12b-it.gguf
```

Optional: the llama.cpp fallbacks for Qwen4 and Inkling, 48 GB. Run this in the same shell:

```bash
gguf unsloth/Qwen4-35B-A3B-GGUF 3260a77d6f04ad2a5b227b1915b6a1d148140fad \
  UD-Q4_K_XL/Qwen4-35B-A3B-UD-Q4_K_XL-00001-of-00002.gguf UD-Q4_K_XL/Qwen4-35B-A3B-UD-Q4_K_XL-00002-of-00002.gguf
gguf ISTA-DASLab/Inkling-2-Mini-GSQ-RCO-GGUF f0da1097633dd7c2f5733e4077cff861be122245 Inkling-2-Mini-GSQ-RCO-IQ3_S.gguf
```

### 6. SearXNG, MCP bridge and project memory

```bash
git clone https://github.com/searxng/searxng.git ~/.local/share/searxng/src
git -C ~/.local/share/searxng/src checkout 3d7dbb6a3
uv venv --python 3.12 ~/.local/share/searxng/venv
uv pip install --python ~/.local/share/searxng/venv/bin/python -r ~/.local/share/searxng/src/requirements.txt

(cd ~/Projects/llm-workspace/mcp && uv sync)
(cd ~/Projects/llm-workspace/memory && uv sync)
```

### 7. Pi

```bash
pnpm add -g @earendil-works/pi-coding-agent@1.11.0
(cd ~/.pi/agent/extensions/web && npm ci)
```

If pnpm reports that its global folder is missing, run `pnpm setup`, open a new shell and try again.

### 8. Start the services

```bash
systemctl --user daemon-reload
systemctl --user enable llama-swap searxng project-memory
```

Log out and in, then check that the models answer. The first request loads the model:

```bash
KEY=$(sed -n 's/^LLAMA_SWAP_API_KEY=//p' ~/.config/llama-swap/env)
curl -s http://127.0.0.1:8080/v1/chat/completions -H "Authorization: Bearer $KEY" -H 'Content-Type: application/json' \
  -d '{"model": "fast", "messages": [{"role": "user", "content": "Say hello."}]}'
```

Replace `fast` (Gemma) with `planner` (Qwen4) or `coder` (Inkling) to test Basalt. If one fails, read its log:
`journalctl --user -u llama-swap -u 'basalt@*' -e`.

### 9. Claude Code (optional)

```bash
claude mcp add --scope user \
  --env LLAMA_SWAP_URL=http://127.0.0.1:8080 \
  --env LLAMA_SWAP_API_KEY="$(sed -n 's/^LLAMA_SWAP_API_KEY=//p' ~/.config/llama-swap/env)" \
  --transport stdio local-llm \
  -- uv --directory "$HOME/Projects/llm-workspace/mcp" run server.py
claude mcp add --scope user --transport http project-memory http://127.0.0.1:8098/mcp
```

To record changes in the project memory, also add `python3 -I ~/Projects/llm-workspace/memory/record.py start` as a
`UserPromptSubmit` hook and the same command with `stop` as a `Stop` hook in `~/.claude/settings.json`.

## More

- Roles, models and flags: `llama-swap/config.yaml`. Other names for the same model are in its `aliases`.
- Background, benchmarks and the reasons behind the settings: [llm-workspace](https://github.com/not-hexil/llm-workspace)
- Upstream projects: [LINKS.md](../LINKS.md#local-ai)
