#!/bin/sh
# Start the local model and the five services in one tmux session, a pane each, and attach to it.
# Each pane runs your shell and types the service's make target into it, so
# Ctrl-C stops the service and leaves the shell: Up and Enter start it again.
# If the session is already running, this only attaches to it.
set -eu

session=bank
services="llm stand api actions pdp guardrail"

if ! tmux has-session -t "$session" 2>/dev/null; then
    # A tmux server that is already running doesn't see this shell's
    # variables, so the ones the services read are passed on explicitly.
    set --
    for name in LLM_PROVIDER_ORDER ROUTING_MODE LLM_TEMPERATURE LOG_LEVEL LLM_CAPTURE_DIR \
        LLM_LOCAL_MODEL LLM_LOCAL_MODEL_PATH ANONYMIZE_CLOUD ANONYMIZE_LOG; do
        value=$(printenv "$name" || true)
        if [ -n "$value" ]; then
            set -- "$@" -e "$name=$value"
        fi
    done

    # The session starts detached, so it gets this terminal's size: a
    # service that starts in a smaller pane keeps its lines wrapped narrow.
    width=$(tput cols 2>/dev/null || echo 200)
    height=$(tput lines 2>/dev/null || echo 50)
    panes=$(tmux new-session -d -P -F '#{pane_id}' -s "$session" \
        -n services -x "$width" -y "$height" -c "$PWD" "$@")
    for _ in 2 3 4 5 6; do
        panes="$panes $(tmux split-window -P -F '#{pane_id}' -t "$session" -c "$PWD")"
        # Keep the panes even, or the next split has no room.
        tmux select-layout -t "$session" tiled
    done
    # Stack the panes one above another, each the full width: a log line
    # stays on one row. Ctrl-b, then z shows one pane on the whole screen
    # and back.
    tmux select-layout -t "$session" even-vertical

    # The service's name on each pane's top border.
    tmux set-option -w -t "$session" pane-border-status top
    tmux set-option -w -t "$session" pane-border-format " #{@service} "

    # Start the services only now, when every pane has its final size.
    set -- $services
    for pane in $panes; do
        # A pane option, not the pane title: shells rewrite the title.
        tmux set-option -p -t "$pane" @service "$1"
        tmux send-keys -t "$pane" "make $1" Enter
        shift
    done
else
    # The running services keep the settings they started with.
    echo "tmux session $session is already running: this shell's variables don't reach it; run make down first" >&2
fi

if [ -n "${TMUX:-}" ]; then
    # Already inside tmux: switch to the session instead of nesting it.
    tmux switch-client -t "$session"
else
    tmux attach-session -t "$session"
fi
