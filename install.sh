#!/bin/bash
# Install or update Hearth: a Python environment (~/.hearth/venv), the `hearth`
# command, a background service (launchd) that also serves the web app, and the
# VS Code extension. Safe to run again: it then updates everything in place.
#
#   git clone https://github.com/JMittelbach/hearth && cd hearth && ./install.sh
#   curl -fsSL https://raw.githubusercontent.com/JMittelbach/hearth/main/install.sh | bash
set -euo pipefail

REPO_URL="${HEARTH_REPO:-https://github.com/JMittelbach/hearth.git}"
HEARTH_HOME="${HEARTH_HOME:-$HOME/.hearth}"
VENV="$HEARTH_HOME/venv"
LABEL="local.hearth"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
BIN_DIR="$HOME/.local/bin"
DOMAIN="gui/$(id -u)"

say()  { printf '\033[38;5;141m▸\033[0m %s\n' "$*"; }
ok()   { printf '\033[38;5;114m✓\033[0m %s\n' "$*"; }
note() { printf '\033[38;5;179m!\033[0m %s\n' "$*"; }
fail() { printf '\033[31m✗ %s\033[0m\n' "$*" >&2; exit 1; }
xml()  { sed -e 's/&/\&amp;/g' -e 's/</\&lt;/g' -e 's/>/\&gt;/g' <<<"$1"; }

[ "$(uname -s)" = Darwin ] && [ "$(uname -m)" = arm64 ] || fail "Hearth needs a Mac with Apple silicon."

# ---------------------------------------------------------------- source
# Run from a checkout, or (curl | bash) fetch one into ~/.hearth/src first.
SELF="${BASH_SOURCE[0]:-}"
REPO=""
if [ -n "$SELF" ] && [ -f "$SELF" ]; then
  dir="$(cd "$(dirname "$SELF")" && pwd)"
  [ -f "$dir/pyproject.toml" ] && [ -d "$dir/hearth" ] && REPO="$dir"
fi
if [ -z "$REPO" ]; then
  command -v git >/dev/null 2>&1 || fail "git is missing. Install the command line tools: xcode-select --install"
  REPO="$HEARTH_HOME/src"
  if [ -d "$REPO/.git" ]; then
    say "Updating $REPO"
    git -C "$REPO" pull --ff-only -q || fail "git pull failed in $REPO"
  else
    say "Downloading Hearth into $REPO"
    mkdir -p "$HEARTH_HOME"
    git clone -q "$REPO_URL" "$REPO" || fail "git clone failed: $REPO_URL"
  fi
  exec /bin/bash "$REPO/install.sh" "$@"
fi

printf '\n  \033[38;5;141m\033[1mHearth\033[0m  local coding agent for your Mac\n\n'

# ---------------------------------------------------------------- python
PY=""
for c in python3.13 python3.12 python3.11 python3.10 python3 /opt/homebrew/bin/python3; do
  if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(sys.version_info < (3, 10))' 2>/dev/null; then
    PY="$(command -v "$c")"; break
  fi
done
[ -n "$PY" ] || fail "Python 3.10 or newer is missing (for example: brew install python@3.12)."

say "Python environment in $VENV"
mkdir -p "$HEARTH_HOME/logs"
[ -x "$VENV/bin/python" ] || "$PY" -m venv "$VENV"
if ! { "$VENV/bin/python" -m pip install -q --upgrade pip &&
       "$VENV/bin/python" -m pip install -q -e "$REPO"; } >"$HEARTH_HOME/logs/install.log" 2>&1; then
  tail -n 30 "$HEARTH_HOME/logs/install.log"
  fail "Installing the Python packages failed (log: $HEARTH_HOME/logs/install.log)"
fi
printf '%s\n' "$REPO" > "$HEARTH_HOME/source"
ok "Hearth $("$VENV/bin/hearth" --version | awk '{print $2}') installed from $REPO"

mkdir -p "$BIN_DIR"
ln -sf "$VENV/bin/hearth" "$BIN_DIR/hearth"
ok "Command: $BIN_DIR/hearth"

# Commands the agent runs should find the same tools as your terminal.
USER_PATH="$(/bin/zsh -lic 'print -r -- $PATH' 2>/dev/null | tail -n 1 || true)"
[ -n "$USER_PATH" ] || USER_PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
USER_PATH="$(tr ':' '\n' <<<"$USER_PATH" | grep -v '/\.claude/' | grep -v '^$' | awk '!seen[$0]++' | paste -sd: -)"
case ":$USER_PATH:" in *":$BIN_DIR:"*) ;; *) USER_PATH="$BIN_DIR:$USER_PATH" ;; esac

PORT="$(HEARTH_HOME="$HEARTH_HOME" "$VENV/bin/python" -c 'from hearth import config; print(config.load()["port"])')"

# ---------------------------------------------------------------- service
say "Background service ($LABEL)"
mkdir -p "$(dirname "$PLIST")"
cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key>
  <array><string>$(xml "$VENV/bin/hearth")</string><string>serve</string></array>
  <key>EnvironmentVariables</key>
  <dict>
    <key>PATH</key><string>$(xml "$USER_PATH")</string>
    <key>HEARTH_HOME</key><string>$(xml "$HEARTH_HOME")</string>
    <key>PYTHONUNBUFFERED</key><string>1</string>
  </dict>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><dict><key>SuccessfulExit</key><false/></dict>
  <key>ProcessType</key><string>Interactive</string>
  <key>StandardOutPath</key><string>$(xml "$HEARTH_HOME/logs/hearth.log")</string>
  <key>StandardErrorPath</key><string>$(xml "$HEARTH_HOME/logs/hearth.log")</string>
</dict>
</plist>
EOF
plutil -lint "$PLIST" >/dev/null || fail "Invalid launchd file: $PLIST"
launchctl bootout "$DOMAIN/$LABEL" 2>/dev/null || true
for _ in 1 2 3 4 5 6 7 8 9 10; do
  launchctl bootstrap "$DOMAIN" "$PLIST" 2>/dev/null && break
  sleep 0.5
done
for _ in $(seq 1 60); do
  curl -sf "http://127.0.0.1:$PORT/api/status" >/dev/null && break
  sleep 0.25
done
curl -sf "http://127.0.0.1:$PORT/api/status" >/dev/null || fail "The service does not start. Log: $HEARTH_HOME/logs/hearth.log"
ok "Web app running at http://127.0.0.1:$PORT (starts again when you log in)"

# ---------------------------------------------------------------- VS Code
CODE="$(command -v code 2>/dev/null || true)"
for app in "/Applications/Visual Studio Code.app" "$HOME/Applications/Visual Studio Code.app"; do
  [ -z "$CODE" ] && [ -x "$app/Contents/Resources/app/bin/code" ] && CODE="$app/Contents/Resources/app/bin/code"
done
if [ -n "$CODE" ]; then
  say "VS Code extension"
  VSIX="$("$VENV/bin/python" "$REPO/scripts/build_vsix.py")"
  "$CODE" --install-extension "$VSIX" --force >/dev/null 2>&1 || fail "Could not install the extension: $VSIX"
  ok "Installed. In VS Code windows that are already open, run \"Developer: Reload Window\" once."
else
  note "VS Code not found; skipped the extension. Run ./install.sh again after installing VS Code."
fi

# ---------------------------------------------------------------- model
if ! "$VENV/bin/hearth" models 2>/dev/null | grep -q '^\*'; then
  MODEL="$(HEARTH_HOME="$HEARTH_HOME" "$VENV/bin/python" -c 'from hearth import config; print(config.load()["model"])')"
  answer="n"
  if { exec 3</dev/tty; } 2>/dev/null; then
    printf '\n  The default model %s (about 6 GB) is not downloaded yet.\n  Download it now? [Y/n] ' "$MODEL"
    read -r answer <&3 || answer="n"
    exec 3<&-
    answer="${answer:-y}"
  fi
  case "$answer" in
    [Yy]*) "$VENV/bin/hearth" pull "$MODEL" || note "Download failed; try again with: hearth pull $MODEL" ;;
    *) note "No model yet. Download one with: hearth pull $MODEL" ;;
  esac
fi

case ":$PATH:" in
  *":$BIN_DIR:"*) ;;
  *) note "$BIN_DIR is not on your PATH. Add it, e.g.: echo 'export PATH=\"\$HOME/.local/bin:\$PATH\"' >> ~/.zprofile" ;;
esac

cat <<EOF

  Done.
    Open:       hearth open       (Safari: File → Add to Dock gives Hearth its own app)
    VS Code:    the flame in the activity bar
    Status:     hearth status
    Update:     hearth update
    Remove:     $REPO/uninstall.sh

EOF
