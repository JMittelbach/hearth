<p><img src="docs/assets/hearth-icon.svg" alt="Hearth pixel icon: a violet flame burning on hearth stones" width="96"></p>

# Hearth

**A local coding agent for your Mac**

Ask Hearth to explain, fix or build something in your project, and it reads files,
edits code and runs commands, like Codex or Claude Code. The model runs on your Mac
with Apple's MLX, so nothing leaves your machine and no Ollama is needed. Use it in
VS Code or in the browser.

![Pixel schematic: VS Code or the browser talks to the Hearth agent, which reads, edits, runs and commits in your project and uses a local MLX model on the GPU; everything stays on your Mac](docs/assets/banner.svg)

## How it works

![Hearth workflow: ask in VS Code or the browser, the local model plans the next step, Hearth reads, edits and runs commands, risky steps need your approval, the context is compacted when it gets full, and you get the answer, the changed files and a commit message](docs/assets/workflow.svg)

Hearth works in steps: the model decides what to look at or change, Hearth runs that
tool in your project folder, and the result goes back to the model until the task is
done. Each turn shows as one compact line; open it to see every step, command output
and diff.

![Schematic previews: the compact activity line of a finished turn, the message queue above the composer, and the context window being compacted at 80 percent](docs/assets/previews.svg)

## Install

You need a Mac with Apple silicon and 16 GB of memory or more, Git, and Python 3.10
or newer. VS Code is optional.

```bash
git clone https://github.com/JMittelbach/hearth.git
cd hearth
./install.sh
```

The installer puts everything in `~/.hearth`: a Python environment, the `hearth`
command, a background service that serves the web app at <http://127.0.0.1:7878>
and starts when you log in, and the VS Code extension. If the default model
(Qwen3.5-9B, 4 bit, about 6 GB) is not on your Mac yet, it offers to download it.

<details>
<summary>One-line install, updates and removal</summary>

To install without cloning first (the source goes to `~/.hearth/src`):

```bash
curl -fsSL https://raw.githubusercontent.com/JMittelbach/hearth/main/install.sh | bash
```

`hearth update` pulls the latest version from GitHub and runs the installer again.
Your chats and settings stay.

`./uninstall.sh` removes the service, the command and the extension. Chats and
settings in `~/.hearth` stay unless you add `--purge`. Models stay in the Hugging
Face cache (`~/.cache/huggingface`).

</details>

## Use it

![Hearth in the browser: the file tree of a small project on the left; in the chat, a finished turn folded into one line (worked for 17 s, edited 1 file, ran 3 commands, read 2 files), the answer, and the changed file with its diff](docs/assets/screenshot.png)

**In VS Code**, click the flame in the activity bar. Hearth works in the open folder.
Select code and press `⌘⌥L` to add it to the chat; file names in the steps open the
file at that line.

**In the browser**, run `hearth open`. The bar on the left switches between chats,
files, source control and agents (`⌘1`–`⌘4`). In Safari, *File → Add to Dock* turns
Hearth into an app of its own.

While Hearth works, press Enter to queue a follow-up; it is sent when the turn ends.
`⌘Enter` (or *Send now* in the queue) hands it to Hearth at its next step instead.
`Esc` stops the turn.

### Safety rules

Choose per chat how much Hearth may do without asking:

| Mode | Edits files | Runs commands |
|---|---|---|
| Ask first | asks | asks; read-only commands such as `ls` or `git status` run freely |
| Auto-edit | freely | asks |
| Full auto | freely | freely |

Some actions always need your OK, in every mode and for agents: deleting files,
discarding changes or rewriting git history, pushing to a remote, commands with
`sudo`, and writing outside the project folder. Installing packages can be added in
*Settings → Permissions*. When you approve a command, *Always allow* remembers it for
that chat; commands you trust everywhere, such as `npm test`, go in the settings.

### Context window

The ring in the composer shows how much of the model's context window the chat
uses, for example `3.3k / 64k` tokens. Everything the model sees counts: your
messages, its answers, file contents and command output.

When a chat reaches 80 % of the window, Hearth compacts it in tiers, cheapest first:

1. **Clear old tool output.** File contents and command output from earlier steps
   become a one-line note. The conversation itself stays word for word, and Hearth
   can read a file again when it needs it.
2. **Summarize.** If that is not enough, the model writes a structured summary (goal,
   your instructions, what is done, what is next) that replaces older turns. The
   latest request and the most recent steps stay verbatim.
3. **Trim.** As a last resort, the largest remaining outputs are cut to their head
   and tail.

Compaction aims for about a third of the window, so it is rare, and a divider in the
chat shows what was compacted. Run it yourself with `/compact` or *Compact now* in
the context popover. The window size (16k to 128k tokens) is a setting: larger
windows need more memory and get slower when full.

### Agents

Agents are tasks that run on their own, for example fixing failing tests every
morning or reviewing the day's changes. In the Agents view, start from a template or
from scratch, then choose a project, a schedule (manual, every few hours or daily)
and how much the agent may do without asking. Every run is a chat you can open and
continue. The badge shows runs waiting for your approval, and a notification tells
you when a run finishes.

### Source control

The source control panel lists changed files with their diffs. Check the files you
want, let the model write the commit message from the diff, and commit. Pull, push
and branches are there too.

## Models

Hearth runs MLX models from Hugging Face. The default,
`mlx-community/Qwen3.5-9B-4bit`, takes about 6 GB of memory plus its cache. On an
M5 Pro it reads about 800 tokens/s and writes about 35 tokens/s.

```bash
hearth pull mlx-community/<model> --use   # download a model and make it the default
hearth models                             # list downloaded models
```

The model loads with the first message and unloads after 20 minutes without use
(configurable), so the idle service needs little memory. For each chat Hearth keeps
a snapshot of the model's cache, so a follow-up starts in a few seconds instead of
re-reading the whole chat. [bench/RESULTS.md](bench/RESULTS.md) compares this with
Ollama.

## Commands

| Command | What it does |
|---|---|
| `hearth open` | Open the web app; starts the service if needed |
| `hearth status` | Show whether Hearth runs and which model is loaded |
| `hearth models` | List downloaded models |
| `hearth pull <model>` | Download a model; `--use` makes it the default |
| `hearth update` | Update from GitHub and reinstall |
| `hearth serve` | Run the service in the foreground |

Settings are in the app (gear icon) and in `~/.hearth/config.json`; logs are in
`~/.hearth/logs`.

## Privacy

Hearth listens only on 127.0.0.1 and refuses requests from other websites. Chats
are stored in `~/.hearth`. Nothing is sent anywhere, apart from model downloads from
Hugging Face.

## Development

```bash
~/.hearth/venv/bin/python -m unittest discover tests
python3 scripts/readme_art.py   # regenerate the pixel art in docs/assets
```

The service is plain Python (a standard-library HTTP server, MLX for the model).
The web app in `hearth/web` is HTML, CSS and JavaScript without dependencies, and
`vscode/` is the extension, packaged by `scripts/build_vsix.py` without Node.
