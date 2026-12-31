#!/bin/bash
# engine.sh <basalt|strata> <server command...>: run a server in the sandbox (no network, no home, no keys) and expose it on 127.0.0.1:8093, or on LIVE_PORT with the caller's credentials removed.
S=$(dirname "$0"); N=$1; shift; E=$HOME/Projects/engines; R=$E/run/$N; M=$HOME/Projects/models; mkdir -p "$R"; rm -f "$R/ready" "$R/stop"
L=/opt/cuda/lib64; [ "$N" = strata ] && L=${LD_DIR:-$E/strata/engine}
bwrap --ro-bind / / --dev-bind /dev /dev --proc /proc --tmpfs /tmp --tmpfs /run --tmpfs "$HOME" --ro-bind "$E" "$E" --ro-bind "$M" "$M" --bind "$R" "$R" --ro-bind "$S/inner.sh" /tmp/inner.sh \
 --unshare-all --die-with-parent --new-session --clearenv --setenv HOME "$R" --setenv PATH "${V:-$E/basalt}/.venv/bin:/usr/bin:/bin" --setenv LANG C.UTF-8 --setenv LD_LIBRARY_PATH "$L" --setenv PYTHONDONTWRITEBYTECODE 1 $(env | sed -n "s/^\(BASALT_[A-Z_]*\)=\([0-9.]*\)$/--setenv \1 \2/p") --chdir "$R" -- /bin/bash /tmp/inner.sh "$R" "$@" & SB=$!
until [ -e "$R/ready" ]; do kill -0 $SB 2>/dev/null || exit 1; sleep 1; done
if [ -n "$LIVE_PORT" ]; then python3 -I "$S/live_proxy.py" "$LIVE_PORT" "$R/s.sock" & else
socat TCP-LISTEN:8093,bind=127.0.0.1,fork,reuseaddr UNIX-CONNECT:"$R/s.sock" & fi; SO=$!
wait $SB; kill $SO 2>/dev/null
