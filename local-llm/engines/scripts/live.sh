#!/bin/bash
# live.sh <qwen4|inkling>: the live Basalt models. Started by basalt@<name>.service, which llama-swap starts and stops.
S=$(dirname "$(readlink -f "$0")"); E=$HOME/Projects/engines; M=$HOME/Projects/models
case $1 in
inkling) export LIVE_PORT=8094; set -- live-inkling $M/Inkling-2-Mini-NVFP4-MX8.basalt --alias inkling-2-mini --temperature 1.0 ;;
qwen4) export LIVE_PORT=8095; set -- live-qwen4 $M/Qwen4-35B-A3B-NVFP4.basalt --alias qwen4-35b-a3b --ple-io ram --temperature 1.0 --top-p 0.95 --top-k 20 --min-p 0.0 ;;
*) echo "unknown model $1"; exit 1 ;;
esac
N=$1; F=$2; shift 2
exec "$S/engine.sh" "$N" "$E/basalt/bin/basalt" serve "$F" --host 127.0.0.1 --port 8092 --kv int8 --fit-max-tokens --max-context 131072 "$@"
