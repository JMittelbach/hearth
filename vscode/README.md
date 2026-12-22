# Hearth for VS Code

A local coding agent: chat, file edits and commands with a model that runs entirely
on your Mac (MLX). This extension is only the interface; the work is done by the
local Hearth service, which `install.sh` sets up.

- The flame in the activity bar opens Hearth for the current folder.
- Select code and press `⌘⌥L` (or right-click → **Send Selection to Hearth**) to
  add it to the chat.
- File names in the activity steps open the file at the right line.
- **Hearth: Open in Editor** opens a second Hearth tab next to your code.

If the view says *Hearth is not running*, click **Start Hearth** or run
`hearth status` in a terminal.
