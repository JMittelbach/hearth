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
`/resume`, `/rename`, `/diff` and `/commit`; type `exit` or press `Ctrl+D` to leave.
`kop exec "…"` runs one request without the chat UI and prints the answer, for scripts.

![Kopernikus in the terminal: tool steps as compact lines (read calc.py, ran the tests, the assertion error), the model's explanation, and an approval box asking "Apply this edit?" with the diff and the options Yes, Yes allow all edits in this chat, and No and tell Kopernikus what to do instead](docs/assets/terminal.png)

While Kopernikus works, press Enter to send a message right away: Kopernikus ends what
it is doing (a reply, a command, an approval it waits for) and reads your message next.
`Tab` queues it instead, to be sent when the turn ends; a queued message has its own
*Send now*. In the terminal, Enter queues and `Alt+Enter` sends now. `Esc` stops the
turn, every time: a step that does not respond within three seconds is left behind.

On a Mac, the microphone button in the chat box takes dictation. Speak, and the words
appear where the cursor is; click again or press Enter to finish, `Esc` to throw them
away. macOS does the recognition, on the Mac itself for most languages. The first use
builds a small helper app, *Kopernikus Dictation*, which asks once for the microphone
and for speech recognition (it needs Apple's Command Line Tools). Dictation follows
the Mac's language; set `dictation_language` (for example `de-DE`) in
`~/.kopernikus/config.json` for another one.

Drop images and files on the chat, or paste them (`Ctrl+V` in the terminal, where you
can also drag a file in). The model looks at images and reads text, code, CSV, PDF,
Word, Excel, PowerPoint and notebook files, up to 50 MB each. Files from the project
(dragged from the explorer, from VS Code or into the terminal) are mentioned by their
path instead of copied.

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

### Chats and storage

Chats are saved while Kopernikus works and are written so that a crash or a power cut
never leaves a broken file. They are stored compressed, so a long chat takes a tenth of
its size or less. Double-click a chat's title to rename it (`/rename` in the terminal);
the trash icon deletes it together with its images and files. *Settings → Storage*
shows what takes up space (chats, attached files, the speed cache, models and logs),
lists the largest chats to open or delete, and sets the size of the speed cache.

### Reasoning effort

Models that can think, such as Qwen3.5, Qwen4, gpt-oss, Gemma 4 and Inkling 2, get an
effort setting in the model menu: off, low, medium or high. Kopernikus detects whether a
model can think and shows the setting only then; for models with their own effort levels
(Qwen4, gpt-oss, Inkling 2) it uses those. The thinking stays folded into one line you can open.

### Agents

Agents are tasks that run on their own, for example fixing failing tests every
morning or reviewing the day's changes. In the Agents view, start from a template or
from scratch, then choose a project, a schedule (manual, every few hours or daily) and
how much the agent may do without asking. Every run is a chat you can open and
continue. The badge shows runs waiting for your approval, and a notification tells
you when a run finishes.

For research projects, the *Reproducibility check* template reviews a project like a
careful co-author: random seeds, absolute paths, pinned software, multiple testing and
data that is dropped without a reason. It recomputes the main numbers, compares them with
the README and the result files, and writes its findings to `REPRODUCIBILITY.md`
without changing anything else.

### Source control

The source control panel lists changed files with their diffs. Check the files you
want, let the model write the commit message from the diff, and commit. Pull, push and
branches are there too. New chats get a short title from the model, so the chat list
reads like a history of your work.

### Editor, terminal, PDF and LaTeX

In the browser, files open beside the chat in tabs, as in VS Code (which has its own
editor, so the VS Code view leaves this out). One click shows a file in a preview tab
that the next file replaces; a double click keeps it open. The editor colors the code,
saves with `⌘S` (`Ctrl+S` on Linux) and asks before it overwrites a file that changed
on disk. PDFs and pictures open in a viewer.

- **Markdown**: Code, Split or Preview. With *Auto* on, the preview follows your
  typing; with it off, the preview changes when you save or press *Render*.
- **LaTeX**: *Compile* (`⌘Enter`) shows the PDF beside the code and the errors with
  their lines; *Auto* compiles after every save. Kopernikus uses whichever of latexmk,
  pdflatex, XeLaTeX, LuaLaTeX or Tectonic is installed. On a Mac,
  `brew install tectonic` is the small option; it downloads the LaTeX packages it needs
  the first time. `% !TEX root = main.tex` in a chapter compiles the main file, and
  `% !TEX program = xelatex` picks the engine.
- **Terminal**: ``Ctrl+` `` opens a terminal at the bottom, in the project folder, with
  your login shell. Several can run side by side, and they keep running when you
  reload the page. *Settings → Editor and terminal* sets the shell and the font size.

### Playful Kopernikus

![Animated pixel art: the Kopernikus astronomer waves his wand while the status line beside him says what he is doing in his own words, such as Heliocentrizing, Stargazing, Doing the moonwalk, Conjuring and Inking the star chart; once he dances, and a small green dragon flies across the starry sky and breathes a puff of fire](docs/assets/working.svg)

While Kopernikus works, the astronomer waves his wand and the status line says what he
is doing in his own words: *Stargazing…* while the model thinks, *Inking the star
chart…* while it writes, *Conjuring…* while a tool runs. Point at the words to see the
plain status. Now and then he dances, and on a long task his dragon may fly by. On some
days he dresses up, and a few more surprises are hidden in the app and the terminal:
try being polite, or keep an eye on the sky on the right nights. The terminal has the
words too. *Settings → Appearance → Playful Kopernikus* turns all of this off, and
when your computer is set to reduce motion, he keeps still.

## Models

![Pixel art: model cards for Qwen3.5 9B (in use, the default), Qwen4 35B-A3B (new, downloading at 60 percent), Devstral Small 2 24B by Mistral AI, Gemma 4 26B-A4B by Google, DeepSeek R1 8B and gpt-oss 20B by OpenAI, each with its download size and the memory it needs; next to them a terminal runs kop pull qwen4 with a pixel progress bar](docs/assets/models.svg)

Open the model menu in the composer and choose **Get more models**. Kopernikus looks at
your computer first: the chip and its GPU, the memory and how much of it a model may
use, and how fast that memory is. Then it sorts the catalog into *Runs well here*,
*Runs, but tight here* and *Too big for this computer*, estimates how fast each model
writes here, and suggests where to start and a smarter model that is still quick.
Filter by family to see only the Mistral, Gemma or DeepSeek models. A download shows a
progress bar; you can stop it and continue later, keep working while it runs, and delete
models you no longer need. In the terminal, `/model` lists and downloads them too, and so
do `kop models` and `kop pull`:

```bash
kop models             # what fits this computer, how fast it runs, what is downloaded
kop pull qwen4         # download Qwen4 35B-A3B, the version that fits this computer
kop pull mistral       # the Mistral model that suits this computer best
kop pull qwen4 --use   # ... and switch to it
```

| Model | By | `kop pull` | Download | Memory |
|---|---|---|---|---|
| Qwen3.5 2B | Alibaba | `2b` | 1.8 GB | 8 GB |
| Qwen3.5 4B | Alibaba | `4b` | 3.1 GB | 16 GB |
| **Qwen3.5 9B**, the default | Alibaba | `9b` | 6.0 GB | 16 GB |
| Qwen3.6 27B | Alibaba | `27b` | 16.1 GB | 36 GB |
| Qwen3.6 35B-A3B | Alibaba | `qwen3.6-35b` | 20.4 GB | 36 GB |
| Qwen3 Coder 30B-A3B | Alibaba | `coder` | 17.2 GB | 36 GB |
| Qwen4 35B-A3B, 3 bit (new) | Alibaba | `qwen4-3bit` | 25.2 GB | 48 GB |
| Qwen4 35B-A3B, 4 bit (new) | Alibaba | `qwen4-4bit` | 32.2 GB | 64 GB |
| Qwen3.5 122B-A10B | Alibaba | `122b` | 69.6 GB | 128 GB |
| Qwen3.5 9B Uncensored | huihui-ai | `9b-uncensored` | 6.0 GB | 16 GB |
| Qwen3 8B Josiefied Uncensored | Gökdeniz Gülmez | `qwen3-josiefied` | 4.6 GB | 16 GB |
| Qwen3.6 35B-A3B Uncensored | huihui-ai | `qwen3.6-35b-uncensored` | 20.4 GB | 36 GB |
| Qwen4 35B-A3B Uncensored (new) | huihui-ai | `qwen4-uncensored` | 30.9 GB | 64 GB |
| Ministral 3 3B | Mistral AI | `ministral-3b` | 2.8 GB | 16 GB |
| Ministral 3 8B | Mistral AI | `ministral-8b` | 5.6 GB | 16 GB |
| Ministral 3 14B | Mistral AI | `ministral-14b` | 8.5 GB | 24 GB |
| Ministral 3 14B Reasoning | Mistral AI | `reasoning` | 8.5 GB | 24 GB |
| Devstral Small 2 24B | Mistral AI | `devstral` | 15.1 GB | 32 GB |
| Mistral Small 4 119B | Mistral AI | `mistral-small` | 67.8 GB | 128 GB |
| DeepSeek R1 8B | DeepSeek | `deepseek` | 4.6 GB | 16 GB |
| Inkling 2 Mini (new) | Thinking Machines | `inkling` | 17.3 GB | 36 GB |
| Gemma 4 E2B | Google | `e2b` | 3.6 GB | 16 GB |
| Gemma 4 E4B | Google | `e4b` | 5.2 GB | 16 GB |
| Gemma 4 12B | Google | `gemma-12b` | 6.8 GB | 16 GB |
| Gemma 4 26B-A4B | Google | `gemma-26b` | 15.4 GB | 32 GB |
| Gemma 4 31B | Google | `gemma-31b` | 18.4 GB | 36 GB |
| gpt-oss 20B | OpenAI | `gpt-oss-20b` | 12.1 GB | 32 GB |
| gpt-oss 120B | OpenAI | `gpt-oss-120b` | 63.4 GB | 128 GB |
| GLM-4.7 Flash | Z.ai | `glm` | 16.9 GB | 36 GB |
| Nemotron 3 Nano 4B | NVIDIA | `nemotron-nano` | 2.3 GB | 16 GB |
| Nemotron 3.5 Lightning 30B-A3B | NVIDIA | `lightning` | 17.8 GB | 36 GB |
| Granite 4.1 8B | IBM | `granite-8b` | 5.3 GB | 16 GB |
| Granite 4.1 30B | IBM | `granite-30b` | 18.1 GB | 36 GB |
| Llama 3.1 8B | Meta | `llama-8b` | 4.5 GB | 16 GB |
| Llama 3.3 70B | Meta | `llama-70b` | 39.7 GB | 96 GB |

The *Uncensored* models are community builds of Qwen with the refusals removed
("abliterated"): they answer requests the original models decline, so what you do with
them is up to you. Kopernikus marks them, never recommends them and picks one only when
you ask for it by name (`kop pull qwen4-uncensored`). Each was checked against
Kopernikus's MLX version without downloading it, but none was run with real weights yet.

*Memory* is what a computer should have for the model to run well: on a Mac a model may
use about three quarters of the memory, with an NVIDIA card the card's own memory counts.
Names like *35B-A3B* mean that 3 of the 35 billion parameters work on each word, which
makes these models fast for their size.

Each family writes its thoughts and tool calls in its own format, and Kopernikus reads
them all. Qwen models are the ones tested most with Kopernikus; the formats of the other
families were checked with their real chat templates. Images work with Qwen models.
Qwen4 and Inkling 2 run on mlx-vlm, and Inkling 2 also uses a small part of mlx-audio;
the installer adds both (`kop update` on an older install). Any other MLX model on
Hugging Face works by its name, such as `kop pull mlx-community/<model>`.

### Speed

On an M5 Pro, Qwen3.5 9B reads about 800 tokens/s and writes 35 to 55 tokens/s; the
first word of an answer arrives after about 0.2 s in a new chat and 0.1 s in a
follow-up. The model loads while you type your first message and unloads after 20
minutes without use (configurable), so the idle service needs little memory. The system
prompt is processed once and shared by all chats, and each chat keeps a snapshot of the
model's cache, so a follow-up never re-reads the whole chat. The snapshots of longer
chats are also kept on disk (the speed cache, 4 GB by default): after a restart, or
once the model has been unloaded, a chat of 9,000 tokens continues after 0.1 s instead
of being read again for 5 to 9 s. If the model starts repeating itself or makes the same
tool call over and over, Kopernikus stops the turn and says so.
[bench/RESULTS.md](bench/RESULTS.md) compares this with Ollama.

Turn on *Memory meter* in the settings to see how much memory the computer and
Kopernikus use, below the message box, in VS Code's status bar and in the terminal.

## Commands

| Command | What it does |
|---|---|
| `kop` | Chat in the terminal about the current folder; `kop "…"` starts with a request |
| `kop exec "…"` | One request without the chat UI (`--mode read\|auto\|full`, `--yes` to allow what needs approval) |
| `kop open` | Open the web app; starts the service if needed |
| `kop status` | Show whether Kopernikus runs and which model is loaded |
| `kop models` | List the models: what fits this computer, how fast it runs, what is downloaded |
| `kop pull <model>` | Download a model by short name (`qwen4`, `9b`, `mistral`, `gemma`) or Hugging Face name; `--use` switches to it |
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
