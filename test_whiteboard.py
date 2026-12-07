#!/usr/bin/env python3
"""Checks for the launcher's project/session naming, the hook and VM boards. Run: python3 test_whiteboard.py
Fakes is_open() and ssh, so it never touches a running whiteboard or the network."""
import base64, json, os, subprocess, sys, tempfile, time
from pathlib import Path
import whiteboard as wb

with tempfile.TemporaryDirectory() as t:
    t = Path(t).resolve()
    for d in ("a/api/src", "a/api/.whiteboard", "b/api", "plain", "my.app:x"):
        (t / d).mkdir(parents=True)
    for repo in ("a/api", "b/api"):
        subprocess.run(["git", "init", "-q", t / repo], check=True)
    (t / "a/api/.whiteboard/01-bugs.md").write_text("x")
    a = wb.session(t / "a/api")

    assert wb.project_root(t / "a/api/src") == t / "a/api", "subfolder uses the git root"
    assert wb.session(wb.project_root(t / "a/api/src")) == a, "subfolder shares the session"
    assert wb.project_root(t / "plain") == t / "plain", "no git: the folder itself"
    assert wb.session(t / "b/api") != a, "same-named folders get different sessions"
    assert not set(".:") & set(wb.session(t / "my.app:x")), "no . or : in session names"
    assert len(wb.session(t / ("x" * 80))) <= 34, "long folder names are cut: herdr's socket path limit"
    assert wb.session(t / ("x" * 80)) != wb.session(t / ("x" * 81)), "cut names still differ by hash"

    wb.is_open = lambda name: name == a  # only project a's whiteboard is open
    text = wb.briefing(t / "a/api/src")
    assert str(t / "a/api/.whiteboard") in text and "Currently on the board: 01-bugs.md" in text, text
    assert wb.briefing(t / "b/api") == "", "other project's whiteboard: silent"
    wb.is_open = lambda name: False
    assert wb.briefing(t / "a/api") == "", "no whiteboard open: silent"

    # VM side: a board someone is streaming counts as open for the hook, until the marker goes stale
    viewer = t / "a/api/.whiteboard" / wb.VIEWER
    viewer.touch()
    assert "01-bugs.md" in wb.briefing(t / "a/api") and wb.VIEWER not in wb.briefing(t / "a/api")
    os.utime(viewer, (time.time() - 60,) * 2)
    assert wb.briefing(t / "a/api") == "", "viewer gone: silent"
    viewer.unlink()

    # apply(): the mirror becomes exactly what the VM sent; names that aren't plain visible files are dropped
    line = lambda files: json.dumps({n: base64.b64encode(c).decode() for n, c in files.items()})
    m = t / "mirror"
    wb.apply(line({"01-a.md": b"a", "02-b.md": b"b", "../evil": b"x", "sub/evil": b"x", ".hidden": b"x", "": b"x"}), m)
    assert sorted(p.name for p in m.iterdir()) == ["01-a.md", "02-b.md"] and not (t / "evil").exists()
    (m / "!offline.md").write_text("stale")
    before = (m / "01-a.md").stat().st_mtime_ns
    wb.apply("\n", m)  # the line sent between changes: nothing happens
    assert (m / "!offline.md").exists()
    wb.apply(line({"01-a.md": b"a", "03-c.md": b"c"}), m)
    assert sorted(p.name for p in m.iterdir()) == ["01-a.md", "03-c.md"], "removed on the VM: removed here"
    assert (m / "01-a.md").stat().st_mtime_ns == before, "unchanged item isn't rewritten"

    # pull() end to end, with an ssh that runs the command on this machine: the script reaches the
    # "VM" on stdin exactly as it would over a real connection
    if os.name != "nt":
        (t / "bin").mkdir()
        (t / "bin/ssh").write_text('#!/bin/sh\nfor cmd; do :; done\nexec sh -c "$cmd"\n')
        (t / "bin/ssh").chmod(0o755)
        vm, m = t / "a/api/.whiteboard", t / "pulled"
        env = {**os.environ, "PATH": f"{t / 'bin'}{os.pathsep}{os.environ['PATH']}"}
        run = subprocess.Popen([sys.executable, wb.HERE / "whiteboard.py", "pull", f"vm:{t / 'a/api/src'}", m], env=env)

        def wait(done, what):
            end = time.time() + 10
            while not done():
                assert time.time() < end, what
                time.sleep(0.05)

        try:
            wait(lambda: (m / "01-bugs.md").is_file(), "the VM's board arrives")
            assert wb.watched(vm), "the VM knows it is being watched"
            (vm / "02-plan.md").write_text("plan é")
            (vm / "01-bugs.md").unlink()
            wait(lambda: sorted(p.name for p in m.iterdir()) == ["02-plan.md"], "changes follow")
            assert (m / "02-plan.md").read_text() == "plan é"
        finally:
            run.kill()
            run.wait()
        wait(lambda: not (vm / wb.VIEWER).exists(), "viewer gone: the VM's stream stops and removes its marker")

        (t / "bin/ssh").write_text("#!/bin/sh\necho 'ssh: connect to host vm: Connection refused' >&2\nexit 255\n")
        run = subprocess.Popen([sys.executable, wb.HERE / "whiteboard.py", "pull", "vm:x", m], env=env)
        try:
            wait(lambda: (m / "!offline.md").is_file(), "a failed connection is reported on the board")
            assert "Connection refused" in (m / "!offline.md").read_text() and (m / "02-plan.md").is_file()
        finally:
            run.kill()
            run.wait()

    # `whiteboard remote`: adds each VM once, refuses what isn't <ssh-target>:<folder>
    cli = lambda *a: subprocess.run([sys.executable, wb.HERE / "whiteboard.py", "remote", *a], cwd=t / "plain",
                                    capture_output=True, text=True)
    cli("me@vm:~/api"), cli("me@vm:~/api")
    assert cli().stdout == "me@vm:~/api\n" and (t / "plain/.whiteboard/.remotes").read_text() == "me@vm:~/api\n"
    assert cli("-oProxyCommand=x:y").returncode and cli("nofolder").returncode

print("ok")
