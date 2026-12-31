#!/bin/bash
# Inside the sandbox: inner.sh <run dir> <server command...>. Serves on 127.0.0.1:8092 and exposes only <run dir>/s.sock. Ends when <run dir>/stop appears.
R=$1; shift; rm -f "$R/stop" "$R/s.sock" "$R/ready"
"$@" > "$R/server.log" 2>&1 & SP=$!
until curl -sf http://127.0.0.1:8092/v1/models >/dev/null 2>&1 && curl -sf http://127.0.0.1:8092/health 2>/dev/null | grep -qE '"loaded": ?true|"status": ?"ok"|ready'; do kill -0 $SP 2>/dev/null || { echo "SERVER ENDED"; tail -n 15 "$R/server.log" | cut -c1-400; exit 1; }; sleep 1; done
socat UNIX-LISTEN:"$R/s.sock",fork,mode=600 TCP:127.0.0.1:8092 &
touch "$R/ready"; echo "ready $(date +%T)"
while [ ! -e "$R/stop" ] && kill -0 $SP 2>/dev/null; do sleep 1; done
kill -0 $SP 2>/dev/null || { echo "SERVER ENDED"; tail -n 15 "$R/server.log" | cut -c1-400; }
kill $SP 2>/dev/null; wait $SP 2>/dev/null; rm -f "$R/stop" "$R/s.sock" "$R/ready"
