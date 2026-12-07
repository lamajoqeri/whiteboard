#!/usr/bin/env python3
"""whiteboard: board on top, herdr below, in a private tmux server. Each project gets its own
tmux session and its own herdr session, both under the same name.

  whiteboard          open (or reattach to) this project's whiteboard
  whiteboard hook     Claude Code SessionStart hook: brief the agent if its project's board is open
  whiteboard session  print this project's session name, e.g. for `herdr --session`
  whiteboard remote <ssh-target>:<folder>   also show the board of a project on a VM (no argument: list them)

A VM's board is streamed over ssh: stream() runs on the VM and prints the board whenever it changes,
pull() runs here and keeps a copy of it that board.py draws next to the local items.

On Windows the multiplexer is psmux, a native tmux port that takes the same commands."""
import base64, json, os, re, shlex, subprocess, sys, time, zlib
from pathlib import Path

# resolve(): the command is a symlink to this file. No __file__ when ssh feeds this script to a VM's python.
HERE = Path(globals().get("__file__", ".")).resolve().parent
VIEWER = ".viewer"  # a VM's stream() touches this in the board folder while someone is watching
MAX_ITEM = 1_000_000  # bytes of one board item sent from a VM; the rest is cut
# Call psmux by its own name: its tmux.exe alias can be shadowed, e.g. by Git Bash's MSYS tmux,
# which can't host Windows programs like herdr.exe.
MUX = "psmux" if os.name == "nt" else "tmux"


def tmux(*args, **kw):
    return subprocess.run([MUX, "-L", "whiteboard", *map(str, args)], **kw)


def project_root(cwd):
    """The git root, else the folder itself, so launcher and hook agree from any subfolder."""
    try:
        git = subprocess.run(["git", "-C", cwd, "rev-parse", "--show-toplevel"],
                             capture_output=True, text=True)
        if git.returncode == 0:
            return Path(git.stdout.strip()).resolve()
    except OSError:  # no git installed
        pass
    return Path(cwd).resolve()


def session(root):
    # tmux names can't contain . or :, and the hash keeps two folders both called "api" apart.
    # ponytail: [:20] keeps herdr's socket path (<config>/sessions/<name>/herdr-client.sock) under
    # the OS limit (~104 bytes), past which its server never starts; a very long home path still overflows.
    return f"wb-{re.sub(r'[^A-Za-z0-9_-]', '_', root.name)[:20]}-{zlib.crc32(str(root).encode())}"


def is_open(name):
    try:  # "=": exact name match; tmux otherwise accepts any session whose name starts with this one
        return tmux("has-session", "-t", f"={name}", capture_output=True).returncode == 0
    except OSError:  # no tmux/psmux installed
        return False


def launch():
    root = project_root(os.getcwd())
    s, board = session(root), root / ".whiteboard"
    pane = f"={s}:"  # pane/option commands need the session written as a window target
    if not is_open(s):
        board.mkdir(exist_ok=True)
        # "--": the rest is the pane's command, run as argv (no shell re-parsing quotes in paths)
        tmux("new-session", "-d", "-s", s, "-c", root, "--", sys.executable, HERE / "board.py", "--watch", board)
        tmux("set", "-t", pane, "status", "off")
        tmux("set", "-t", pane, "mouse", "on")  # drag the divider to resize
        if MUX == "tmux":  # psmux doesn't forward passthrough yet
            tmux("set", "-t", pane, "allow-passthrough", "on")
    # Add herdr below the board: on a new session, and again if its pane closed (its server stopped,
    # e.g. for a herdr update), otherwise reattaching shows the board alone. A named herdr session
    # per project: the default one is shared, so every project would show the same herdr.
    running = tmux("list-panes", "-t", pane, "-F", "#{pane_current_command}", capture_output=True, text=True)
    if "herdr" not in [c.removesuffix(".exe") for c in running.stdout.splitlines()]:  # psmux: herdr.exe
        tmux("split-window", "-v", "-l", "65%", "-t", pane, "-c", root, "--", "herdr", "--session", s)
    attach = [MUX, "-L", "whiteboard", "attach", "-t", f"={s}"]
    if os.name == "nt":  # no exec on Windows: run tmux and pass on its exit code
        sys.exit(subprocess.run(attach).returncode)
    os.execvp(MUX, attach)  # become tmux, so the terminal talks to it directly


def briefing(cwd):
    """What the hook tells an agent working in cwd: nothing unless its project's whiteboard is open.
    The project's herdr session can be attached without the board too (`herdr --session <name>`), so
    how the agent was started can't tell if a board is showing; whether its whiteboard session is open does."""
    root = project_root(cwd)
    board = root / ".whiteboard"
    if not is_open(session(root)) and not watched(board):
        return ""
    items = " ".join(sorted(p for p in os.listdir(board) if not p.startswith("."))) if board.is_dir() else ""
    return f"""You are running inside **whiteboard**: the user sees a whiteboard pane above this chat, rendered live from {board}. It holds long-lived info the user will refer back to (bug lists, plans, decisions, diagrams). Short-lived discussion stays in chat.

- One file per item: NN-name.md for text, NN-name.mmd for a Mermaid flowchart (graph TD/LR only). NN sets left-to-right order.
- Items render left to right in alphabetical order, wrapping into rows; anything past the pane edge is cut off. Keep each one compact and narrow (~40 columns of text).
- Update items in place as things change (e.g. tick off a bug with [x]). Delete the file when the user is done with it.
- When you put something on the board, say so in one line instead of repeating it in chat.

Currently on the board: {items}
"""


def watched(board):
    """On a VM: is someone's whiteboard showing this board right now? stream() touches the marker
    twice a second, so a marker older than 5s means the viewer is gone."""
    try:
        return time.time() - (board / VIEWER).stat().st_mtime < 5
    except OSError:
        return False


def stream(folder):
    """Runs on the VM, started by pull() over ssh. Prints the project's whole board as one JSON line
    ({name: base64 content}) at the start and after every change, and an empty line twice a second in
    between: when the viewer is gone that write fails, which is how this process learns to exit."""
    board = project_root(os.path.expanduser(folder)) / ".whiteboard"
    board.mkdir(exist_ok=True)
    last = None
    try:
        while True:
            (board / VIEWER).touch()
            line = ""
            try:
                files = sorted(p for p in board.iterdir() if p.is_file() and not p.name.startswith("."))
                now = [(p.name, p.stat().st_mtime_ns, p.stat().st_size) for p in files]
                if now != last:
                    # ponytail: resends every item on any change; send only changed ones if boards get big
                    line = json.dumps({p.name: base64.b64encode(p.open("rb").read(MAX_ITEM)).decode() for p in files})
                    last = now
            except FileNotFoundError:  # file deleted mid-scan; next pass catches up
                pass
            print(line, flush=True)
            time.sleep(0.5)
    except (BrokenPipeError, KeyboardInterrupt):
        pass
    finally:
        (board / VIEWER).unlink(missing_ok=True)
        try:  # python flushes stdout again at exit; point it away from the dead pipe so that stays quiet
            os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        except OSError:
            pass


def apply(line, mirror):
    """Make the local copy of a VM's board match one line from stream()."""
    if not line.strip():  # the empty line stream() sends between changes
        return
    # The VM chooses the names: take plain visible file names only, never a path out of the mirror.
    files = {n: base64.b64decode(c) for n, c in json.loads(line).items()
             if n and Path(n).name == n and not n.startswith(".")}
    mirror.mkdir(parents=True, exist_ok=True)
    for old in mirror.iterdir():
        if old.name not in files and not old.name.startswith("."):
            old.unlink()
    for name, data in files.items():
        f = mirror / name
        if not f.is_file() or f.read_bytes() != data:  # untouched files keep their mtime: no needless redraw
            f.write_bytes(data)


def pull(spec, mirror):
    """Keep mirror/ a copy of the board at spec (<ssh-target>:<folder>), reconnecting forever.
    Nothing is installed on the VM: ssh feeds it this very script, which then runs stream()."""
    target, _, folder = spec.partition(":")
    mirror = Path(mirror)
    # BatchMode: never stop to ask for a password, there is no terminal here to answer on.
    # ServerAlive*: notice a dead connection within 30s. "--": a target can't pass for an ssh option.
    # The remote shell re-splits the command, so quote the folder ourselves; "~" still means home
    # because stream() expands it.
    ssh = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "ServerAliveInterval=15",
           "-o", "ServerAliveCountMax=2", "--", target,
           "python3 - stream " + shlex.quote(folder or ".")]
    board = os.getppid()  # board.py started us; if it dies without stopping us, the parent changes
    while os.getppid() == board:  # ponytail: never changes on Windows, there only board.py's own cleanup stops us
        with open(HERE / "whiteboard.py", "rb") as script:
            run = subprocess.Popen(ssh, stdin=script, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                   encoding="utf-8", errors="replace")
        for line in run.stdout:  # at least one every half second while connected
            if os.getppid() != board:
                run.terminate()
                return
            apply(line, mirror)
        why = (run.stderr.read().strip().splitlines() or ["connection closed"])[-1]
        run.wait()
        # Keep the last board seen and say on the board itself that it is stale ("!" sorts first).
        mirror.mkdir(parents=True, exist_ok=True)
        (mirror / "!offline.md").write_text(f"{spec}\nnot connected, retrying:\n{why}\n", encoding="utf-8")
        time.sleep(5)


def remote(root, spec):
    """Add a VM's board to this project's whiteboard, or list the ones added. They are lines in
    .whiteboard/.remotes; an open board picks up changes to it, including lines deleted by hand."""
    remotes = root / ".whiteboard" / ".remotes"
    known = remotes.read_text().splitlines() if remotes.is_file() else []
    if spec and spec not in known:
        if ":" not in spec or spec.startswith("-"):
            sys.exit("usage: whiteboard remote <ssh-target>:<folder>   e.g. whiteboard remote me@devbox:~/code/api")
        remotes.parent.mkdir(exist_ok=True)
        known.append(spec)
        remotes.write_text("\n".join(known) + "\n")
    print("\n".join(known))


def hook():
    try:  # Claude Code sends the session as JSON on stdin, including the agent's working folder
        cwd = json.load(sys.stdin).get("cwd") or os.getcwd()
    except ValueError:
        cwd = os.getcwd()
    print(briefing(cwd), end="")


if __name__ == "__main__":
    if sys.argv[1:] == ["hook"]:
        hook()
    elif sys.argv[1:] == ["session"]:
        print(session(project_root(os.getcwd())))
    elif sys.argv[1:2] == ["remote"] and len(sys.argv) <= 3:
        remote(project_root(os.getcwd()), "".join(sys.argv[2:]))
    elif sys.argv[1:2] == ["stream"] and len(sys.argv) == 3:
        stream(sys.argv[2])
    elif sys.argv[1:2] == ["pull"] and len(sys.argv) == 4:
        pull(sys.argv[2], sys.argv[3])
    else:
        launch()
