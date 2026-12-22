#!/bin/bash
# Remove Kopernikus. Chats and settings in ~/.kopernikus are kept unless you pass --purge.
# Downloaded models stay in the Hugging Face cache.
set -uo pipefail

KOPERNIKUS_HOME="${KOPERNIKUS_HOME:-$HOME/.kopernikus}"
LABEL="local.kopernikus"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
UNIT="$HOME/.config/systemd/user/kopernikus.service"
PIDFILE="$KOPERNIKUS_HOME/kopernikus.pid"

if [ "$(uname -s)" = Darwin ]; then
  launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null && echo "✓ Service stopped"
  rm -f "$PLIST"
else
  if [ -f "$UNIT" ]; then
    systemctl --user disable --now kopernikus.service >/dev/null 2>&1 && echo "✓ Service stopped"
    rm -f "$UNIT"
    systemctl --user daemon-reload >/dev/null 2>&1
  fi
  # A server started without systemd (install.sh's fallback) keeps its pid in $PIDFILE.
  pid="$(cat "$PIDFILE" 2>/dev/null)"
  case "$pid" in '' | *[!0-9]*) pid="" ;; esac
  if [ -n "$pid" ] && [[ "$(tr '\0' ' ' 2>/dev/null <"/proc/$pid/cmdline")" == *"kopernikus serve"* ]]; then
    kill "$pid" 2>/dev/null && echo "✓ Server stopped"
    for _ in $(seq 1 40); do kill -0 "$pid" 2>/dev/null || break; sleep 0.25; done
  fi
  rm -f "$PIDFILE"
fi
for cmd in kopernikus kop; do
  if [ -L "$HOME/.local/bin/$cmd" ] && [[ "$(readlink "$HOME/.local/bin/$cmd")" == "$KOPERNIKUS_HOME/"* ]]; then
    rm -f "$HOME/.local/bin/$cmd" && echo "✓ Removed the $cmd command"
  fi
done
if [ "$(uname -s)" = Darwin ]; then
  CODE="$(command -v code 2>/dev/null || true)"
  APP_CODE="/Applications/Visual Studio Code.app/Contents/Resources/app/bin/code"
  [ -z "$CODE" ] && [ -x "$APP_CODE" ] && CODE="$APP_CODE"
  [ -n "$CODE" ] && "$CODE" --uninstall-extension local.kopernikus >/dev/null 2>&1 && echo "✓ Removed the VS Code extension"
else
  for c in code code-insiders codium; do
    command -v "$c" >/dev/null 2>&1 && "$c" --uninstall-extension local.kopernikus >/dev/null 2>&1 &&
      echo "✓ Removed the VS Code extension ($c)"
  done
fi

if [ "${1:-}" = "--purge" ]; then
  rm -rf "$KOPERNIKUS_HOME" && echo "✓ Deleted $KOPERNIKUS_HOME"
else
  rm -rf "$KOPERNIKUS_HOME/venv"
  echo "Chats and settings stay in $KOPERNIKUS_HOME (delete everything: ./uninstall.sh --purge)."
fi
echo "Models stay in ~/.cache/huggingface (free the space with: hf cache rm <model>)."
