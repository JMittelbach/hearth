#!/bin/bash
# Remove Hearth. Chats and settings in ~/.hearth are kept unless you pass --purge.
# Downloaded models stay in the Hugging Face cache.
set -uo pipefail

HEARTH_HOME="${HEARTH_HOME:-$HOME/.hearth}"
LABEL="local.hearth"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"

launchctl bootout "gui/$(id -u)/$LABEL" 2>/dev/null && echo "✓ Service stopped"
rm -f "$PLIST"
if [ -L "$HOME/.local/bin/hearth" ] && [[ "$(readlink "$HOME/.local/bin/hearth")" == "$HEARTH_HOME/"* ]]; then
  rm -f "$HOME/.local/bin/hearth" && echo "✓ Removed the hearth command"
fi
CODE="$(command -v code 2>/dev/null || true)"
APP_CODE="/Applications/Visual Studio Code.app/Contents/Resources/app/bin/code"
[ -z "$CODE" ] && [ -x "$APP_CODE" ] && CODE="$APP_CODE"
[ -n "$CODE" ] && "$CODE" --uninstall-extension local.hearth >/dev/null 2>&1 && echo "✓ Removed the VS Code extension"

if [ "${1:-}" = "--purge" ]; then
  rm -rf "$HEARTH_HOME" && echo "✓ Deleted $HEARTH_HOME"
else
  rm -rf "$HEARTH_HOME/venv"
  echo "Chats and settings stay in $HEARTH_HOME (delete everything: ./uninstall.sh --purge)."
fi
echo "Models stay in ~/.cache/huggingface (free the space with: hf cache rm <model>)."
