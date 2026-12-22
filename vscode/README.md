# Kopernikus for VS Code

A local coding agent: chat, file edits and commands with a model that runs entirely
on your Mac or Linux computer (MLX). This extension is only the interface; the work is done by the
local Kopernikus service, which `install.sh` sets up.

- The planet in the activity bar opens Kopernikus for the current folder.
- Select code and press `⌘⌥L` (`Ctrl+Alt+L` on Linux, or right-click → **Send Selection to Kopernikus**) to
  add it to the chat.
- File names in the activity steps open the file at the right line.
- **Kopernikus: Open in Editor** opens a second Kopernikus tab next to your code.

If the view says *Kopernikus is not running*, click **Start Kopernikus** or run
`kop status` in a terminal.
