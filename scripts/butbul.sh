#!/usr/bin/env bash
# Unattended: Rabbi Butbul's series first, then the other Q&A series. Each time transcribe,
# then divide into questions.
#
#     scripts/butbul.sh                  Ctrl-C stops it; run it again to go on
#     scripts/butbul.sh --divide-first   first divide what is already transcribed
#
# Each step skips what is already done. Transcription and Qwen never share the GPU: the
# server runs only while dividing.
set -u
cd "$(dirname "$0")/.."

BUTBUL=(--series r-butbul-halichot-olam --series r-butbul-sichat-hulin)
OTHERS=(--series r-eliyaho-q-a --series r-avraham-yosef-shamor-vezachor --series r-chaim-eideles-derech-chaim)
SERVER_LOG=data/llama-server.log
server=""

say() { echo; echo "=== $(date '+%a %H:%M') $*"; }

stop_server() {
    [ -n "$server" ] || return 0
    kill "$server" 2>/dev/null
    wait "$server" 2>/dev/null
    server=""
}
trap stop_server EXIT
trap 'echo; echo "stopped; run it again to go on"; exit 130' INT TERM

transcribe() {
    say "transcribing: $*"
    uv run python -m data_pipelines.pipelines.audio.run "$@" || say "transcription ended with an error, going on"
}

divide() {
    say "dividing into questions: $*"
    # The command in config.toml, [splitting].
    data/tools/llama.cpp/build/bin/llama-server --port 8090 --jinja -ngl 99 -c 196608 -np 4 --spec-type draft-mtp \
        -m data/models/qwen4-35b-a3b-q8/UD-Q8_K_XL/Qwen4-35B-A3B-UD-Q8_K_XL-00001-of-00002.gguf \
        >"$SERVER_LOG" 2>&1 &
    server=$!
    until curl -sf -o /dev/null http://localhost:8090/health; do
        if ! kill -0 "$server" 2>/dev/null; then
            say "Qwen's server didn't start, see $SERVER_LOG; going on without dividing"
            server=""
            return
        fi
        sleep 2
    done
    uv run python -m data_pipelines.splitting.run split --setting qwen4_q8 "$@" || say "dividing ended with an error, going on"
    stop_server
}

if pgrep -f "data_pipelines.pipelines.audio.run" >/dev/null; then
    echo "a transcription is running; stop it first (Ctrl-C in its window)"
    exit 1
fi
if curl -s -o /dev/null http://localhost:8090/health; then
    echo "something already uses port 8090, probably another llama-server; stop it first"
    exit 1
fi

if [ "${1:-}" = --divide-first ]; then
    divide "${BUTBUL[@]}"
fi
# Apart: one run goes by series id, which would put the daily halacha first.
transcribe "${BUTBUL[@]}"
transcribe --series r-butbul-halacha-yomit
# Not the daily halacha: each is one question, and the lesson's title already asks it.
divide "${BUTBUL[@]}"
transcribe
divide "${BUTBUL[@]}" "${OTHERS[@]}"
say "all done"
