# whiteboard
an effort to make coding with an agent (or many) resemble discussing with a colleague in front of a whiteboard

## Requirements
- [herdr](https://herdr.dev) 0.8.2 or newer (first release with Windows support out of beta)
- Python 3.9 or newer
- tmux on macOS/Linux, [psmux](https://github.com/psmux/psmux) on Windows
- Optional, for `.mmd` diagrams: [mermaid-ascii](https://github.com/AlexanderGrooff/mermaid-ascii/releases),
  saved as `bin/mermaid-ascii` (`bin/mermaid-ascii.exe` on Windows) in this repo

## Install

### macOS / Linux
```sh
git clone https://github.com/lamajoqeri/whiteboard.git ~/Projects/whiteboard
ln -s ~/Projects/whiteboard/whiteboard.py ~/.local/bin/whiteboard  # any folder on your PATH
```

### Windows (not yet tested)
```powershell
winget install psmux
git clone https://github.com/lamajoqeri/whiteboard.git $HOME\Projects\whiteboard
# put the repo folder on your PATH, so `whiteboard` runs whiteboard.cmd
$p = [Environment]::GetEnvironmentVariable("Path", "User")
[Environment]::SetEnvironmentVariable("Path", "$p;$HOME\Projects\whiteboard", "User")
```

### Agent hook (both)
Tells Claude Code agents about the board when their project's whiteboard is open.
Add to `~/.claude/settings.json` (Windows: `%USERPROFILE%\.claude\settings.json`), using your clone's path:
```json
"hooks": {
  "SessionStart": [
    { "matcher": "*", "hooks": [
      { "type": "command", "command": "python3 '/Users/you/Projects/whiteboard/whiteboard.py' hook", "timeout": 5 }
    ] }
  ]
}
```
On Windows the command is `py -3 "C:/Users/you/Projects/whiteboard/whiteboard.py" hook`.
If you already have SessionStart hooks, add this one to that list.

## Agents on a VM
herdr can run agents on another machine over SSH (`herdr machine add <ssh-target>`). Those agents keep
their board on that machine, in their project's `.whiteboard/` folder there. To see it on your whiteboard:
```sh
cd my-project                              # the local project whose whiteboard you look at
whiteboard remote me@devbox:~/code/api     # same SSH target as for herdr, then the project folder on the VM
```
- The VM's items appear after the local ones and follow changes within a second. An open whiteboard
  picks up the new VM right away.
- It runs over plain `ssh`, without asking for a password: the target needs key or agent login
  (`ssh me@devbox true` must work without a prompt). If the connection drops, the board keeps the last
  items, says so in a "not connected" item, and retries every 5 seconds.
- The VM needs `python3` (3.9+) and nothing else for this. For its agents to be told about the board,
  clone this repo there too and add the agent hook above to the VM's `~/.claude/settings.json`; they
  are briefed while someone is viewing their board.
- `whiteboard remote` lists a project's VMs. To remove one, delete its line from `.whiteboard/.remotes`.
- Not yet tried against a real VM (the tests use a stand-in `ssh` that runs on the same machine), and
  the VM side assumes macOS/Linux.

## Use
- `cd` into a project and run `whiteboard`: the board is on top, herdr below. Run it again to reattach.
- Each project has its own herdr session, named like its whiteboard (`whiteboard session` prints the name).
  To make a bare `herdr` open the current project's session too, add to `~/.zshrc` or `~/.bashrc`:
  `herdr() { [ $# -eq 0 ] && set -- --session "$(whiteboard session)"; command herdr "$@"; }`
  PowerShell (not yet tested), in the file `$PROFILE` names:
  `function herdr { if ($args.Count) { herdr.exe @args } else { herdr.exe --session (whiteboard session) } }`
- Board items live in the project's `.whiteboard/` folder, one file per item.
- See open whiteboards: `tmux -L whiteboard ls`. Close one: `tmux -L whiteboard kill-session -t <name>`
  (`psmux` instead of `tmux` on Windows). Its herdr keeps running, agents included, until
  `herdr session stop <name>`.
- Tests: `python3 test_board.py` and `python3 test_whiteboard.py`.
