#!/bin/sh
# CI only (macOS, Linux and Windows builds): start the engine with a given FreeCAD Python (optionally under scripts/trace_runtime.py), run the
# tests that work without a browser against it, stop it. Results go to <out>/tests.txt; the browser tests
# (Playwright + Chrome) are not run here.
#   PY=<FreeCAD python> FC=<FreeCAD folder> PORT=<port> TRACE=0|1 [PYPATH=<PYTHONPATH for kernel tests>] sh .github/scripts/mac_tests.sh <out dir>
# Exits 1 when the engine doesn't start or a test fails, except math_smoke (written for the mock engine, it
# stops at build_blade on the real one): a file missing from a trimmed runtime fails the step.
set -u
OUTD=$1
mkdir -p "$OUTD"
T="$OUTD/tests.txt"; : > "$T"
# The engine exits at once on SIGTERM (and Windows can't send it one), so the tracer's final write never runs there:
# it also writes every TRACE_EVERY seconds.
[ "$TRACE" = 1 ] && export TRACE_EVERY="${TRACE_EVERY:-5}"
PYPATH=${PYPATH:-$FC/lib}   # Windows: "$FC/bin;$FC/lib"
# In Git Bash $PWD is /d/a/..., which Windows Python can't open (no plugins, no docs): give it D:/a/... instead
ROOT=$PWD; command -v cygpath > /dev/null && ROOT=$(cygpath -m "$PWD")
export FREECAD_DIR="$FC" GROMA_ROOT="$ROOT" GROMA_PORT="$PORT" GROMA_URL="http://127.0.0.1:$PORT/"
# CI only: the exerciser drives the engine with no GromaCAD window, and import_model reaches a local file; let that
# through here. A normal install never sets this, so a hijacked agent with no window open is still refused.
export GROMA_ALLOW_AGENT_ACTIONS_WITHOUT_WINDOW=1
if [ "$TRACE" = 1 ]; then
  "$PY" scripts/trace_runtime.py "$OUTD/trace-engine.json" > "$OUTD/engine.log" 2>&1 &
else
  "$PY" engine/server.py > "$OUTD/engine.log" 2>&1 &
fi
ENG=$!
up=0
for i in $(seq 120); do curl -sf "${GROMA_URL}api/status" && up=1 && break; sleep 0.5; done
echo; echo "engine up: $up"
if [ $up != 1 ]; then cat "$OUTD/engine.log"; kill -KILL $ENG 2>/dev/null; exit 1; fi

BAD=0
run() {
  echo "=== $*" >> "$T"; s=$(date +%s); n=$(wc -l < "$T")
  if "$@" >> "$T" 2>&1; then r=PASS; else r=FAIL; case "$*" in *math_smoke*) ;; *) BAD=$((BAD + 1)) ;; esac; fi
  echo "=== $r ($(( $(date +%s) - s ))s): $*" | tee -a "$T"
  # what went wrong, in the job's own log too
  [ $r = PASS ] || tail -n +$((n + 1)) "$T" | grep -A12 "^FAIL\|^Traceback\|Error" | cut -c1-400 | head -40
}
kernel() {   # a test that imports FreeCAD itself (no server); traced too when TRACE=1
  if [ "$TRACE" = 1 ]; then
    run env PYTHONPATH="$PYPATH" "$PY" scripts/trace_runtime.py "$OUTD/trace-$1.json" --script "tests/$1.py"
  else
    run env PYTHONPATH="$PYPATH" "$PY" "tests/$1.py"
  fi
}

run "$PY" .github/scripts/engine_exercise.py
kernel chamfer_smoke
kernel transform_smoke
kernel custom_features_smoke
kernel sheetmetal_engine
kernel frames_engine
kernel surface_features_engine
kernel step_colours_engine
kernel advanced_shapes_engine
kernel surface_check_engine
run "$PY" tests/measure_engine.py --port "$PORT"
run "$PY" tests/units_test.py
run "$PY" tests/math_smoke.py          # known to stop at build_blade on the real engine (written for --mock)

# wait for the tracer's next periodic write, so it holds everything the tests loaded
[ "$TRACE" = 1 ] && sleep $(( ${TRACE_EVERY%.*} + 3 ))
kill -TERM $ENG
for i in $(seq 40); do kill -0 $ENG 2>/dev/null || break; sleep 0.5; done
kill -0 $ENG 2>/dev/null && { echo "engine still running after TERM"; kill -KILL $ENG; }
if [ "$TRACE" = 1 ]; then
  ls -l "$OUTD"/trace-*.json
  [ -s "$OUTD/trace-engine.json" ] || { echo "no trace of the engine itself: a runtime built from this would miss files"; exit 1; }
fi
grep -n "Traceback\|Error" "$OUTD/engine.log" | head -20 > "$OUTD/engine-errors.txt"
[ -s "$OUTD/engine-errors.txt" ] && { echo "engine.log mentions errors:"; cat "$OUTD/engine-errors.txt"; }
echo "unexpected test failures: $BAD"
[ $BAD = 0 ]
