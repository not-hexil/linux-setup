#!/bin/bash
# wait_vram.sh: wait up to 8 s until the stopped engine's GPU memory is free. Without it the next model starts too early and runs out of memory.
for i in $(seq 40); do [ "$(nvidia-smi --query-gpu=memory.used --format=csv,noheader,nounits)" -lt 1500 ] && exit 0; sleep 0.2; done
exit 0
