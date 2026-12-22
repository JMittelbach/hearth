<p><img src="docs/assets/kopernikus-icon.svg" alt="Kopernikus pixel icon: a violet planet with a golden ring among small stars" width="96"></p>

# Kopernikus

**A local coding agent for macOS and Linux**

Ask Kopernikus to explain, fix or build something in your project, and it reads files,
edits code and runs commands, like Codex or Claude Code. The model runs on your own
computer with Apple's MLX, so nothing leaves your machine and no Ollama is needed.
Use it in VS Code, in the browser or in the terminal.

![Pixel schematic: a pixel astronomer next to a diagram. VS Code, the browser or the terminal talks to the Kopernikus agent, which reads, edits, runs and commits in your project and uses a local MLX model on the GPU; everything stays on your computer](docs/assets/banner.svg)

## How it works

![Kopernikus workflow: ask in VS Code, the browser or the terminal, the local model plans the next step, Kopernikus reads, edits and runs commands in a sandbox, risky steps need your approval, the context tidies itself while you read, and you get the answer, the changed files and a commit message](docs/assets/workflow.svg)

Kopernikus works in steps: the model decides what to look at or change, Kopernikus runs
that tool in your project folder, and the result goes back to the model until the task
is done. Each turn shows as one compact line; open it to see every step, command output
and diff.

![Schematic previews: the compact activity line of a finished turn, the message queue above the composer, and the context being tidied in the background whenever it passes half the window](docs/assets/previews.svg)

## Install

One command, on a Mac with Apple silicon or on Linux:

```bash
curl -fsSL https://raw.githubusercontent.com/JMittelbach/kopernikus/main/install.sh | bash
```

Or from a clone, if you want the source next to your other projects:

```bash
git clone https://github.com/JMittelbach/kopernikus.git
cd kopernikus
./install.sh
```

That is all. The installer sets up the `kop` command, the web app at
<http://127.0.0.1:7878> (a background service that starts when you log in) and the VS
Code extension, and offers to download the model that suits your computer. If you say
no, your first message downloads it.

| | macOS | Linux |
|---|---|---|
| Machine | Apple silicon, 16 GB of memory or more | x86_64 or arm64 with glibc 2.35 or newer (Ubuntu 22.04, Debian 12, Fedora 36 or later); an NVIDIA GPU makes it fast, the CPU works but is slow |
| Software | Git, Python 3.11 or newer | Git, Python 3.11 or newer, optionally bubblewrap for the sandbox |

VS Code is optional on both.

<details>
<summary>What the installer does, updates and removal</summary>

Everything goes to `~/.kopernikus`: a Python environment, the `kopernikus` and `kop`
commands, the service (launchd on macOS, systemd on Linux) and the VS Code extension.
The one-line install keeps its source in `~/.kopernikus/src`. On Linux the installer
picks the MLX build for your GPU (CUDA 12 or 13) or the CPU, and without a GPU it
suggests the smaller Qwen3.5-4B. To choose the build yourself, run
`KOPERNIKUS_MLX=cpu ./install.sh` (or `cuda12`, `cuda13`).

`kop update` pulls the latest version from GitHub and runs the installer again.
Your chats and settings stay.

`./uninstall.sh` removes the service, the commands and the extension. Chats and
settings in `~/.kopernikus` stay unless you add `--purge`. Models stay in the Hugging
Face cache (`~/.cache/huggingface`); delete them in the app's model list first if you
want the space back.

</details>

## Use it

![Kopernikus in the browser: the chat list on the left with titles the model wrote, such as Fix the add function; in the chat, a finished turn folded into one line (worked for 11 s, edited 1 file, ran 3 commands, read 3 files), the answer, and the changed file with its diff; below, the composer with the approval mode Approve for me and the model picker](docs/assets/screenshot.png)

**In VS Code**, click the planet in the activity bar. Kopernikus works in the open
folder. Select code and press `⌘⌥L` (`Ctrl+Alt+L` on Linux) to add it to the chat; file
names in the steps open the file at that line.

**In the browser**, run `kop open`. The bar on the left switches between chats, files,
source control and agents. The file explorer works like VS Code's: compact folders,
file icons, and VS Code's git colors (a letter on changed files, a dot on folders with
changes, gray for ignored ones), with New File, New Folder and a right-click menu. In Safari, *File → Add to Dock* turns Kopernikus into an
app of its own; in Chrome, *Install page as app* does the same.

**In the terminal**, run `kop` in your project folder, or `kop "fix the failing test"`
to start with a request. Type `/` for commands such as `/model`, `/effort`, `/mode`,
`/resume`, `/diff` and `/commit`. `kop exec "…"` runs one request without the chat UI
and prints the answer, for scripts.

![Kopernikus in the terminal: tool steps as compact lines (read calc.py, ran the tests, the assertion error), the model's explanation, and an approval box asking "Apply this edit?" with the diff and the options Yes, Yes allow all edits in this chat, and No and tell Kopernikus what to do instead](docs/assets/terminal.png)

While Kopernikus works, press Enter to queue a follow-up; it is sent when the turn
ends. `⌘Enter` in the browser (`Ctrl+Enter` on Linux) or `Alt+Enter` in the terminal
hands it to Kopernikus at its next step instead. `Esc` stops the turn. Paste a
screenshot or drop an image into the composer (`Ctrl+V` in the terminal), and the
model looks at it.

### Approvals and the sandbox

Choose per chat how much Kopernikus may do without asking, in the composer or with
`Shift+Tab` in the terminal:

| Mode | Edits files | Runs commands |
|---|---|---|
| Read only | asks | asks; read-only commands such as `ls` or `git status` run freely |
| Auto-edit | freely | asks |
| Approve for me | freely | freely |

Some actions always need your OK, in every mode and for agents: deleting files,
discarding changes or rewriting git history, pushing to a remote, commands with
`sudo`, and writing outside the project folder. Installing packages can be added in
*Settings → Permissions*. When you approve a command, *Always allow* remembers it for
that chat; commands you trust everywhere, such as `npm test`, go in the settings.

Commands that run without asking run in the operating system's sandbox (Seatbelt on
macOS, bubblewrap on Linux): they can write only inside the project, temporary folders
and build caches, and read-only commands can neither write nor use the network. If the
sandbox stops a command, Kopernikus asks whether it may run outside it. Saying no
ends the turn, as in Codex: tell Kopernikus what to do instead.

### Context that tidies itself

Everything the model sees counts towards its context window: your messages, its
answers, file contents and command output. You never have to manage it. After a turn,
while you read, Kopernikus tidies a chat that fills more than half the window: old
tool output becomes a one-line note (Kopernikus reads a file again when it needs it),
and if that is not enough, the model writes a structured summary of the earlier work.
Your latest request and the most recent steps stay word for word, and the next message
starts right away. If a single long turn fills the window, the same happens on the
spot. `/compact` or *Compact now* does it by hand. The window size (16k to 128k tokens)
is a setting: larger windows need more memory and get slower when full.

### Reasoning effort

Models that can think, such as Qwen3.5 and Qwen4, get an effort setting in the model
menu: off, low, medium or high. Kopernikus detects whether a model can think and shows
the setting only then; for Qwen4 it uses the model's own effort levels. The thinking stays folded into one line you can open.

### Agents

Agents are tasks that run on their own, for example fixing failing tests every
morning or reviewing the day's changes. In the Agents view, start from a template or
from scratch, then choose a project, a schedule (manual, every few hours or daily) and
how much the agent may do without asking. Every run is a chat you can open and
continue. The badge shows runs waiting for your approval, and a notification tells
you when a run finishes.

### Source control

The source control panel lists changed files with their diffs. Check the files you
want, let the model write the commit message from the diff, and commit. Pull, push and
branches are there too. New chats get a short title from the model, so the chat list
reads like a history of your work.

## Models

![Pixel art: model cards for Qwen3.5 9B (in use, the default), Qwen4 35B-A3B (new, downloading at 60 percent), Qwen3.5 35B-A3B, Qwen3 Coder 30B-A3B, Qwen3.5 4B and 2B, each with its download size and the memory it needs; next to them a terminal runs kop pull qwen4 with a pixel progress bar](docs/assets/models.svg)

Open the model menu in the composer and choose **Get more models**: Kopernikus lists
the models that work well with it, shows which ones fit your computer, and downloads
the one you pick with a progress bar. You can stop a download and continue it later,
keep working while it runs, and delete models you no longer need. In the terminal,
`/model` lists and downloads them too, and so does `kop pull`:

```bash
kop pull qwen4         # download Qwen4 35B-A3B, the version that fits this computer
kop pull qwen4 --use   # ... and switch to it
kop models             # what fits this computer and what is downloaded
```

| Model | `kop pull` | Download | Memory |
|---|---|---|---|
| Qwen3.5 2B | `2b` | 1.8 GB | 8 GB |
| Qwen3.5 4B | `4b` | 3.1 GB | 8 GB |
| **Qwen3.5 9B**, the default | `9b` | 6.0 GB | 16 GB |
| Qwen3 Coder 30B-A3B | `coder` | 17.2 GB | 32 GB |
| Qwen3.5 35B-A3B | `qwen3.5-35b` | 20.4 GB | 36 GB |
| Qwen4 35B-A3B, 3 bit (new) | `qwen4-3bit` | 25.2 GB | 48 GB |
| Qwen4 35B-A3B, 4 bit (new) | `qwen4-4bit` | 32.2 GB | 64 GB |

*Memory* is what a computer should have for the model to run well. Any other MLX model
on Hugging Face works by its name, such as `kop pull mlx-community/<model>`; Qwen models
use the tools most reliably.

### Speed

On an M5 Pro, Qwen3.5 9B reads about 800 tokens/s and writes 35 to 55 tokens/s; the
first word of an answer arrives after about 0.2 s in a new chat and 0.1 s in a
follow-up. The model loads while you type your first message and unloads after 20
minutes without use (configurable), so the idle service needs little memory. The system
prompt is processed once and shared by all chats, and each chat keeps a snapshot of the
model's cache, so a follow-up never re-reads the whole chat.
[bench/RESULTS.md](bench/RESULTS.md) compares this with Ollama.

## Commands

| Command | What it does |
|---|---|
| `kop` | Chat in the terminal about the current folder; `kop "…"` starts with a request |
| `kop exec "…"` | One request without the chat UI (`--mode read\|auto\|full`, `--yes` to allow what needs approval) |
| `kop open` | Open the web app; starts the service if needed |
| `kop status` | Show whether Kopernikus runs and which model is loaded |
| `kop models` | List the models: what fits this computer and what is downloaded |
| `kop pull <model>` | Download a model by short name (`qwen4`, `9b`) or Hugging Face name; `--use` switches to it |
| `kop update` | Update from GitHub and reinstall |
| `kop serve` | Run the service in the foreground |

Settings are in the app (gear icon) and in `~/.kopernikus/config.json`; logs are in
`~/.kopernikus/logs`.

## Privacy

Kopernikus listens only on 127.0.0.1. It refuses requests from other websites, and the
VS Code extension proves itself with a token only your user account can read. Chats
are stored in `~/.kopernikus`. Nothing is sent anywhere, apart from model downloads
from Hugging Face.

## Development

```bash
~/.kopernikus/venv/bin/python -m unittest discover tests
python3 scripts/readme_art.py   # regenerate the pixel art in docs/assets
```

The service is plain Python (a standard-library HTTP server, MLX for the model). The
web app in `kopernikus/web` is HTML, CSS and JavaScript without dependencies, the
terminal UI uses prompt_toolkit and rich, and `vscode/` is the extension, packaged by
`scripts/build_vsix.py` without Node.
