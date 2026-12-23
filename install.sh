#!/bin/bash
# Install or update Kopernikus: a Python environment (~/.kopernikus/venv), the `kopernikus`
# and `kop` commands, a background service (launchd on macOS, systemd on Linux) that also
# serves the web app, and the VS Code extension. Safe to run again: it then updates
# everything in place.
#
#   git clone https://github.com/JMittelbach/kopernikus && cd kopernikus && ./install.sh
#   curl -fsSL https://raw.githubusercontent.com/JMittelbach/kopernikus/main/install.sh | bash
#
# On Linux it picks the MLX build itself: CUDA for an NVIDIA GPU, otherwise the CPU build.
# To choose yourself: KOPERNIKUS_MLX=cpu (or cuda12, cuda13) ./install.sh
set -euo pipefail

REPO_URL="${KOPERNIKUS_REPO:-https://github.com/JMittelbach/kopernikus.git}"
KOPERNIKUS_HOME="${KOPERNIKUS_HOME:-$HOME/.kopernikus}"
VENV="$KOPERNIKUS_HOME/venv"
LABEL="local.kopernikus"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
BIN_DIR="$HOME/.local/bin"
DOMAIN="gui/$(id -u)"
OS="$(uname -s)"
LOG="$KOPERNIKUS_HOME/logs/kopernikus.log"
UNIT="$HOME/.config/systemd/user/kopernikus.service"   # Linux
PIDFILE="$KOPERNIKUS_HOME/kopernikus.pid"              # Linux without systemd
SMALL_MODEL="mlx-community/Qwen3.5-4B-4bit"            # offered on Linux without a GPU

say()  { printf '\033[38;5;141m▸\033[0m %s\n' "$*"; }
ok()   { printf '\033[38;5;114m✓\033[0m %s\n' "$*"; }
note() { printf '\033[38;5;179m!\033[0m %s\n' "$*"; }
fail() { printf '\033[31m✗ %s\033[0m\n' "$*" >&2; exit 1; }
xml()  { sed -e 's/&/\&amp;/g' -e 's/</\&lt;/g' -e 's/>/\&gt;/g' <<<"$1"; }
# A quoted value for a systemd unit file; with "exec" also for ExecStart, which expands $.
unitq() {
  local v="${1//\\/\\\\}"
  v="${v//\"/\\\"}"; v="${v//%/%%}"
  if [ "${2:-}" = exec ]; then v="${v//\$/\$\$}"; fi
  printf '"%s"' "$v"
}
# Is the dotted version $1 at least $2?
at_least() {
  awk -v a="$1" -v b="$2" 'BEGIN { n = split(a, x, "."); m = split(b, y, ".")
    for (i = 1; i <= (n > m ? n : m); i++) if (x[i] + 0 != y[i] + 0) exit (x[i] + 0 < y[i] + 0) }'
}

case "$OS/$(uname -m)" in
  Darwin/arm64 | Linux/x86_64 | Linux/aarch64) ;;
  Darwin/*) fail "Kopernikus needs a Mac with Apple silicon." ;;
  Linux/*) fail "Kopernikus on Linux needs an x86_64 or arm64 (aarch64) machine." ;;
  *) fail "Kopernikus runs on macOS (Apple silicon) and Linux." ;;
esac
if [ "$OS" = Linux ]; then
  GLIBC="$(getconf GNU_LIBC_VERSION 2>/dev/null | awk '{print $2}' || true)"
  [ -n "$GLIBC" ] || fail "MLX needs a Linux with glibc (Ubuntu, Debian, Fedora, Arch, ...); musl systems such as Alpine do not work."
  at_least "$GLIBC" 2.35 || fail "MLX needs glibc 2.35 or newer (Ubuntu 22.04, Debian 12, Fedora 36 or later); this system has $GLIBC."
fi

# ---------------------------------------------------------------- source
# Run from a checkout, or (curl | bash) fetch one into ~/.kopernikus/src first.
SELF="${BASH_SOURCE[0]:-}"
REPO=""
if [ -n "$SELF" ] && [ -f "$SELF" ]; then
  dir="$(cd "$(dirname "$SELF")" && pwd)"
  [ -f "$dir/pyproject.toml" ] && [ -d "$dir/kopernikus" ] && REPO="$dir"
fi
if [ -z "$REPO" ]; then
  if ! command -v git >/dev/null 2>&1; then
    [ "$OS" = Darwin ] && fail "git is missing. Install the command line tools: xcode-select --install"
    fail "git is missing. Install it with your package manager, for example: sudo apt install git"
  fi
  REPO="$KOPERNIKUS_HOME/src"
  if [ -d "$REPO/.git" ]; then
    say "Updating $REPO"
    git -C "$REPO" pull --ff-only -q || fail "git pull failed in $REPO"
  else
    say "Downloading Kopernikus into $REPO"
    mkdir -p "$KOPERNIKUS_HOME"
    git clone -q "$REPO_URL" "$REPO" || fail "git clone failed: $REPO_URL"
  fi
  exec /bin/bash "$REPO/install.sh" "$@"
fi

if [ "$OS" = Darwin ]; then FOR="your Mac"; else FOR="Linux"; fi
printf '\n  \033[38;5;141m\033[1mKopernikus\033[0m  local coding agent for %s\n\n' "$FOR"

# ---------------------------------------------------------------- migrate from Hearth
# Kopernikus used to be called Hearth (macOS only): take over its chats and settings, remove the rest.
OLD_HOME="$HOME/.hearth"
if [ "$OS" = Darwin ] && { [ -d "$OLD_HOME" ] || [ -f "$HOME/Library/LaunchAgents/local.hearth.plist" ]; }; then
  say "Moving over from Hearth"
  launchctl bootout "$DOMAIN/local.hearth" 2>/dev/null || true
  rm -f "$HOME/Library/LaunchAgents/local.hearth.plist"
  if [ -L "$BIN_DIR/hearth" ]; then rm -f "$BIN_DIR/hearth"; fi
  if [ -d "$OLD_HOME" ]; then
    mkdir -p "$KOPERNIKUS_HOME"
    for item in sessions config.json agents.json attachments; do
      if [ -e "$OLD_HOME/$item" ] && [ ! -e "$KOPERNIKUS_HOME/$item" ]; then mv "$OLD_HOME/$item" "$KOPERNIKUS_HOME/$item"; fi
    done
    rm -rf "$OLD_HOME"
  fi
  OLD_CODE="$(command -v code 2>/dev/null || true)"
  [ -z "$OLD_CODE" ] && [ -x "/Applications/Visual Studio Code.app/Contents/Resources/app/bin/code" ] &&
    OLD_CODE="/Applications/Visual Studio Code.app/Contents/Resources/app/bin/code"
  [ -n "$OLD_CODE" ] && "$OLD_CODE" --uninstall-extension local.hearth >/dev/null 2>&1 || true
  ok "Chats and settings moved to $KOPERNIKUS_HOME"
fi

# ---------------------------------------------------------------- MLX build (Linux)
# On Linux mlx-lm brings no MLX backend of its own: CUDA for an NVIDIA GPU, otherwise CPU.
MLX=""
if [ "$OS" = Linux ]; then
  MLX="${KOPERNIKUS_MLX:-}"
  why="KOPERNIKUS_MLX"
  if [ -z "$MLX" ]; then
    MLX="cpu"
    why="no NVIDIA GPU found"
    if command -v nvidia-smi >/dev/null 2>&1; then
      driver="$(nvidia-smi --query-gpu=driver_version --format=csv,noheader 2>/dev/null | head -n 1 | tr -d ' ' || true)"
      cap="$(nvidia-smi --query-gpu=compute_cap --format=csv,noheader 2>/dev/null | head -n 1 | tr -d ' ' || true)"
      [[ "$driver" =~ ^[0-9]+(\.[0-9]+)*$ ]] || driver=""
      [[ "$cap" =~ ^[0-9]+\.[0-9]+$ ]] || cap=""
      if [ -z "$driver" ]; then
        why="nvidia-smi does not answer"
      elif [ -n "$cap" ] && ! at_least "$cap" 7.5; then
        why="the NVIDIA GPU is too old for MLX: compute capability $cap, MLX needs 7.5"
      elif at_least "$driver" 580; then
        MLX="cuda13"; why="NVIDIA driver $driver"
      elif at_least "$driver" 550.54.14; then
        MLX="cuda12"; why="NVIDIA driver $driver"
      else
        why="NVIDIA driver $driver is too old for MLX, which needs 550.54 or newer"
      fi
    fi
  fi
  case "$MLX" in
    cpu)
      say "MLX build: CPU ($why)"
      note "The model runs on the CPU, where a 9B model answers slowly." ;;
    cuda12) say "MLX build: CUDA 12 ($why)" ;;
    cuda13) say "MLX build: CUDA 13 ($why)" ;;
    *) fail "KOPERNIKUS_MLX must be cpu, cuda12 or cuda13, not \"$MLX\"." ;;
  esac
fi

# ---------------------------------------------------------------- python
PY=""
if [ "$OS" = Darwin ]; then
  for c in python3.13 python3.12 python3.11 python3 /opt/homebrew/bin/python3; do
    if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2>/dev/null; then
      PY="$(command -v "$c")"; break
    fi
  done
  [ -n "$PY" ] || fail "Python 3.11 or newer is missing (for example: brew install python@3.12)."
else
  # MLX for Linux needs Python 3.11 or newer.
  for c in python3.13 python3.12 python3.11 python3; do
    if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2>/dev/null; then
      PY="$(command -v "$c")"; break
    fi
  done
  if [ -z "$PY" ]; then
    if command -v apt-get >/dev/null 2>&1; then
      command -v python3 >/dev/null 2>&1 &&
        fail "Kopernikus needs Python 3.11 or newer, this is $(python3 -V 2>&1). Install a newer one: sudo apt install python3.11 python3.11-venv"
      fail "Python 3 is missing. Install it with: sudo apt install python3 python3-venv"
    fi
    fail "Python 3.11 or newer is missing. Install it with your package manager."
  fi
fi

say "Python environment in $VENV"
mkdir -p "$KOPERNIKUS_HOME/logs"
if [ "$OS" = Darwin ]; then
  [ -x "$VENV/bin/python" ] || "$PY" -m venv "$VENV"
else
  # Start over when the MLX build changes or an earlier attempt left a broken environment.
  if [ -d "$VENV" ] && { [ "$(cat "$VENV/mlx-build" 2>/dev/null || true)" != "$MLX" ] ||
                         ! "$VENV/bin/python" -m pip --version >/dev/null 2>&1; }; then
    rm -rf "$VENV"
  fi
  if [ ! -x "$VENV/bin/python" ] && ! "$PY" -m venv "$VENV" >"$KOPERNIKUS_HOME/logs/install.log" 2>&1; then
    rm -rf "$VENV"
    pyver="$("$PY" -c 'import sys; print("%d.%d" % sys.version_info[:2])')"
    pkg="python$pyver-venv"
    [ "$(python3 -c 'import sys; print("%d.%d" % sys.version_info[:2])' 2>/dev/null || true)" = "$pyver" ] && pkg="python3-venv"
    command -v apt-get >/dev/null 2>&1 && fail "Python's venv module is missing. Install it with: sudo apt install $pkg"
    fail "Could not create the Python environment with $PY (log: $KOPERNIKUS_HOME/logs/install.log)"
  fi
  printf '%s\n' "$MLX" > "$VENV/mlx-build"
fi
MLX_REQ=""
[ -n "$MLX" ] && MLX_REQ="mlx-lm[$MLX]"
if ! { "$VENV/bin/python" -m pip install -q --upgrade pip &&
       "$VENV/bin/python" -m pip install -q -e "$REPO" ${MLX_REQ:+"$MLX_REQ"}; } >"$KOPERNIKUS_HOME/logs/install.log" 2>&1; then
  tail -n 30 "$KOPERNIKUS_HOME/logs/install.log"
  fail "Installing the Python packages failed (log: $KOPERNIKUS_HOME/logs/install.log)"
fi
# Image support and the newest model kinds (Qwen4, Inkling 2): mlx-vlm without its
# declared dependencies (they pull in pandas, opencv, fastapi and more); pillow and
# requests are all it needs here. Inkling 2 also reads mlx-audio's signal functions,
# which need nothing but MLX and NumPy.
if ! { "$VENV/bin/python" -m pip install -q pillow requests &&
       "$VENV/bin/python" -m pip install -q --no-deps "mlx-vlm==0.8.6" "mlx-audio==0.6.13"; } >>"$KOPERNIKUS_HOME/logs/install.log" 2>&1; then
  note "Image support could not be installed; everything else works"
fi
if [ -n "$MLX" ] && ! "$VENV/bin/python" -c 'import mlx.core as mx; mx.eval(mx.ones(4) * 2)' >>"$KOPERNIKUS_HOME/logs/install.log" 2>&1; then
  tail -n 5 "$KOPERNIKUS_HOME/logs/install.log"
  [ "$MLX" = cpu ] && fail "MLX does not run here (log: $KOPERNIKUS_HOME/logs/install.log)"
  fail "MLX's $MLX build does not run here (log: $KOPERNIKUS_HOME/logs/install.log). Use the CPU build instead: KOPERNIKUS_MLX=cpu $REPO/install.sh"
fi
printf '%s\n' "$REPO" > "$KOPERNIKUS_HOME/source"
ok "Kopernikus $("$VENV/bin/kopernikus" --version | awk '{print $2}') installed from $REPO"

mkdir -p "$BIN_DIR"
ln -sf "$VENV/bin/kopernikus" "$BIN_DIR/kopernikus"
if [ ! -e "$BIN_DIR/kop" ] || [[ "$(readlink "$BIN_DIR/kop" || true)" == "$KOPERNIKUS_HOME/"* ]]; then
  ln -sf "$VENV/bin/kop" "$BIN_DIR/kop"
  ok "Commands: $BIN_DIR/kopernikus and kop"
else
  ok "Command: $BIN_DIR/kopernikus"
  note "$BIN_DIR/kop is another program; left it alone (use kopernikus instead of kop)."
fi

# Commands the agent runs should find the same tools as your terminal.
if [ "$OS" = Darwin ]; then
  USER_PATH="$(/bin/zsh -lic 'print -r -- $PATH' 2>/dev/null | tail -n 1 || true)"
  [ -n "$USER_PATH" ] || USER_PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
else
  USER_PATH="${PATH:-/usr/local/bin:/usr/bin:/bin}"
fi
USER_PATH="$(tr ':' '\n' <<<"$USER_PATH" | grep -v '/\.claude/' | grep -v '^$' | awk '!seen[$0]++' | paste -sd: -)"
case ":$USER_PATH:" in *":$BIN_DIR:"*) ;; *) USER_PATH="$BIN_DIR:$USER_PATH" ;; esac

PORT="$(KOPERNIKUS_HOME="$KOPERNIKUS_HOME" "$VENV/bin/python" -c 'from kopernikus import config; print(config.load()["port"])')"

# ---------------------------------------------------------------- service
if [ "$OS" = Darwin ]; then
  say "Background service ($LABEL)"
  mkdir -p "$(dirname "$PLIST")"
  cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key>
  <array><string>$(xml "$VENV/bin/kopernikus")</string><string>serve</string></array>
  <key>EnvironmentVariables</key>
  <dict>
    <key>PATH</key><string>$(xml "$USER_PATH")</string>
    <key>KOPERNIKUS_HOME</key><string>$(xml "$KOPERNIKUS_HOME")</string>
    <key>PYTHONUNBUFFERED</key><string>1</string>
  </dict>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><dict><key>SuccessfulExit</key><false/></dict>
  <key>ProcessType</key><string>Interactive</string>
  <key>StandardOutPath</key><string>$(xml "$KOPERNIKUS_HOME/logs/kopernikus.log")</string>
  <key>StandardErrorPath</key><string>$(xml "$KOPERNIKUS_HOME/logs/kopernikus.log")</string>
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
  curl -sf "http://127.0.0.1:$PORT/api/status" >/dev/null || fail "The service does not start. Log: $KOPERNIKUS_HOME/logs/kopernikus.log"
  ok "Web app running at http://127.0.0.1:$PORT (starts again when you log in)"
else
  up() {   # does the web app answer? (curl is not always installed)
    local url="http://127.0.0.1:$PORT/api/status"
    if command -v curl >/dev/null 2>&1; then curl -sf --noproxy '*' "$url" >/dev/null; return; fi
    "$VENV/bin/python" -c 'import sys, urllib.request as u; u.build_opener(u.ProxyHandler({})).open(sys.argv[1], timeout=2)' "$url" >/dev/null 2>&1
  }
  wait_up() { for _ in $(seq 1 60); do up && return 0; sleep 0.25; done; up; }
  # A server an earlier run started without systemd: stop it, the new one takes over.
  pid="$(cat "$PIDFILE" 2>/dev/null || true)"
  case "$pid" in '' | *[!0-9]*) pid="" ;; esac
  if [ -n "$pid" ] && [[ "$(tr '\0' ' ' 2>/dev/null <"/proc/$pid/cmdline" || true)" == *"kopernikus serve"* ]]; then
    kill "$pid" 2>/dev/null || true
    for _ in $(seq 1 40); do kill -0 "$pid" 2>/dev/null || break; sleep 0.25; done
  fi
  rm -f "$PIDFILE"

  if command -v systemctl >/dev/null 2>&1 && systemctl --user show-environment >/dev/null 2>&1; then
    say "Background service (systemd user unit kopernikus.service)"
    mkdir -p "$(dirname "$UNIT")"
    cat > "$UNIT" <<EOF
[Unit]
Description=Kopernikus, a local coding agent (web app and VS Code backend)

[Service]
ExecStart=$(unitq "$VENV/bin/kopernikus" exec) serve
Environment=$(unitq "PATH=$USER_PATH")
Environment=$(unitq "KOPERNIKUS_HOME=$KOPERNIKUS_HOME")
Environment=PYTHONUNBUFFERED=1
Restart=on-failure
RestartSec=2
StandardOutput=append:${LOG//%/%%}
StandardError=append:${LOG//%/%%}

[Install]
WantedBy=default.target
EOF
    { systemctl --user daemon-reload &&
      systemctl --user enable kopernikus.service >/dev/null 2>&1 &&
      systemctl --user restart kopernikus.service; } || fail "The service does not start. Details: systemctl --user status kopernikus"
    wait_up || fail "The service does not start. Log: $LOG"
    ok "Web app running at http://127.0.0.1:$PORT (starts again when you log in)"
    [ "$(loginctl show-user "$(id -un)" --property=Linger --value 2>/dev/null || true)" = yes ] ||
      note "It stops when you log out. To keep it running (e.g. on a server): loginctl enable-linger $(id -un)"
  else
    say "Background service (systemd user services are not available here: a plain background process)"
    if up; then
      note "Kopernikus already runs at http://127.0.0.1:$PORT, started some other way. Restart it to use this version."
    else
      nohup env PATH="$USER_PATH" KOPERNIKUS_HOME="$KOPERNIKUS_HOME" PYTHONUNBUFFERED=1 \
        "$VENV/bin/kopernikus" serve >>"$LOG" 2>&1 </dev/null &
      echo "$!" > "$PIDFILE"
      wait_up || fail "The service does not start. Log: $LOG"
    fi
    ok "Web app running at http://127.0.0.1:$PORT (after a reboot, start it again with: kop serve)"
  fi
fi

# ---------------------------------------------------------------- VS Code
if [ "$OS" = Darwin ]; then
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
else
  CODES=""
  for c in code code-insiders codium; do
    if command -v "$c" >/dev/null 2>&1; then CODES="$CODES $c"; fi
  done
  if [ -n "$CODES" ]; then
    say "VS Code extension"
    VSIX="$("$VENV/bin/python" "$REPO/scripts/build_vsix.py")"
    for c in $CODES; do
      if "$c" --install-extension "$VSIX" --force >/dev/null 2>&1; then
        ok "Installed with $c. In VS Code windows that are already open, run \"Developer: Reload Window\" once."
      else
        note "Could not install the extension with $c. Try it yourself: $c --install-extension $VSIX"
      fi
    done
  else
    note "VS Code (code, code-insiders or codium) not found; skipped the extension. Run ./install.sh again after installing VS Code."
  fi
fi

# ---------------------------------------------------------------- model
# The model in the settings; for the default on a small computer, the one that suits it.
read -r MODEL SIZE HAVE SWITCH <<< "$(KOPERNIKUS_HOME="$KOPERNIKUS_HOME" "$VENV/bin/python" -c '
from kopernikus import config, models
cfg = config.load()
m = cfg["model"]
if m == config.DEFAULTS["model"]:
    m = models.recommended(models.memory_gb())
e = models.entry(m)
print(m, round(e["size_gb"]) if e else 0, int(models.local_path(m) is not None), int(m != cfg["model"]))
' 2>/dev/null || true)"
if [ -n "$MODEL" ] && [ "$HAVE" != 1 ]; then
  USE=""
  [ "$SWITCH" = 1 ] && USE="--use"
  about=""
  [ "${SIZE:-0}" != 0 ] && about=" (about $SIZE GB)"
  line1="The model $MODEL$about is not downloaded yet."
  line2="Download it now?"
  # Without a GPU, offer a smaller model than the 9B default (unless you picked another one).
  if [ "$MLX" = cpu ] && [ "$MODEL" = "$("$VENV/bin/python" -c 'from kopernikus import config; print(config.DEFAULTS["model"])')" ]; then
    line1="On the CPU the default model $MODEL$about answers slowly."
    line2="Download the smaller $SMALL_MODEL (about 3 GB) and make it the default?"
    MODEL="$SMALL_MODEL"
    USE="--use"
  fi
  answer="n"
  if { exec 3</dev/tty; } 2>/dev/null; then
    printf '\n  %s\n  %s [Y/n] ' "$line1" "$line2"
    read -r answer <&3 || answer="n"
    exec 3<&-
    answer="${answer:-y}"
  fi
  case "$answer" in
    [Yy]*) "$VENV/bin/kopernikus" pull "$MODEL" ${USE:+"$USE"} || note "Download failed; try again with: kop pull $MODEL${USE:+ $USE}" ;;
    *) note "No model yet. Your first message downloads it, or run: kop pull $MODEL${USE:+ $USE}" ;;
  esac
fi

case ":$PATH:" in
  *":$BIN_DIR:"*) ;;
  *)
    if [ "$OS" = Darwin ]; then rc="~/.zprofile"; elif [ "${SHELL##*/}" = zsh ]; then rc="~/.zshrc"; else rc="~/.bashrc"; fi
    note "$BIN_DIR is not on your PATH. Add it, e.g.: echo 'export PATH=\"\$HOME/.local/bin:\$PATH\"' >> $rc" ;;
esac

if [ "$OS" = Darwin ]; then
  OPEN="kop open       (Safari: File → Add to Dock gives Kopernikus its own app)"
elif [ -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ]; then
  OPEN="kop open       (Chrome: ⋮ → Cast, save, and share → Install page as app)"
else
  OPEN="http://127.0.0.1:$PORT   (from another computer: ssh -L $PORT:127.0.0.1:$PORT ${HOSTNAME:-this-machine})"
fi

# Commands that run without asking go through the OS sandbox: Seatbelt on macOS, bubblewrap on Linux.
if [ "$OS" = Linux ] && ! command -v bwrap >/dev/null 2>&1; then
  note "bubblewrap is not installed, so commands that run without asking are not sandboxed. Install it, e.g.: sudo apt install bubblewrap"
fi

cat <<EOF

  Done.
    Terminal:   kop            (chat about the current folder)
    Open:       $OPEN
    VS Code:    the Kopernikus icon in the activity bar
    Models:     kop models     (or the model menu in the app: Get more models)
    Status:     kop status
    Update:     kop update
    Remove:     $REPO/uninstall.sh

EOF
