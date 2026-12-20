"""Regression tests for the conftest live-system guard's argv handling.

The guard must treat only argv[0] of a list/tuple command as the executable
(arguments are data: a file named ``skill`` is not the ``skill`` binary),
while still scanning every token of wrapper invocations like ``bash -c``.
All blocked-case commands use patterns that match no real process, so a
guard regression cannot kill anything.
"""

import os
import subprocess
import sys
from pathlib import Path

import pytest


def test_argv_arguments_are_not_treated_as_executables(tmp_path):
    """A file argument whose basename is a killer name must not trip the
    guard (the path contains "hermes" via the pytest tmp root)."""
    target = tmp_path / "skill"
    target.write_text("just a filename\n")
    result = subprocess.run(["cat", str(target)], capture_output=True, text=True, check=False)
    assert result.returncode == 0
    assert "just a filename" in result.stdout


def test_direct_killer_argv_is_still_blocked():
    with pytest.raises(RuntimeError, match="live-system guard"):
        subprocess.run(["pkill", "-f", "hermes-guard-regression-nomatch"], check=False)


def test_wrapped_killer_command_is_still_blocked():
    """argv[0]-only scanning must not exempt commands hidden behind a
    shell wrapper."""
    with pytest.raises(RuntimeError, match="live-system guard"):
        subprocess.run(["bash", "-c", "pkill -f hermes-guard-regression-nomatch"], check=False)


def test_env_wrapped_killer_command_is_still_blocked():
    with pytest.raises(RuntimeError, match="live-system guard"):
        subprocess.run(["env", "GUARD_TEST=1", "pkill", "-f", "hermes-guard-regression-nomatch"], check=False)


def test_gateway_start_inside_a_container_exec_is_not_blocked():
    """``docker exec <ctr> hermes gateway start`` launches the gateway INSIDE the container,
    where it cannot reach the host's systemd unit or webhook port; tests/docker/ depends on it.
    The binary is a stub so the argv stays exact without needing a Docker daemon."""
    import os
    import stat

    stub_dir = os.path.join(os.environ["HERMES_HOME"], "stub-bin")
    os.makedirs(stub_dir, exist_ok=True)
    stub = os.path.join(stub_dir, "docker")
    with open(stub, "w") as fh:
        fh.write("#!/bin/sh\nexit 0\n")
    os.chmod(stub, os.stat(stub).st_mode | stat.S_IXUSR)
    result = subprocess.run(
        [stub, "exec", "-u", "hermes", "ctr", "sh", "-c", "hermes -p prof gateway start"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0


def test_gateway_start_on_the_host_is_still_blocked():
    with pytest.raises(RuntimeError, match="REAL.*gateway runtime"):
        subprocess.run(["python", "-m", "hermes_cli.main", "gateway", "start"], check=False)


# Binaries live under a path that does not exist, so a guard regression fails the test with
# FileNotFoundError / exit 127 instead of tearing down the runner's own user manager.
_NO = "/nonexistent-live-guard-regression"


_SYSTEMCTL = f"{_NO}/systemctl"
_LOGINCTL = f"{_NO}/loginctl"


@pytest.mark.parametrize(
    "cmd",
    [
        # loginctl verbs
        [_LOGINCTL, "disable-linger", "guard-nomatch"],
        [_LOGINCTL, "--no-ask-password", "terminate-user", "guard-nomatch"],
        [_LOGINCTL, "kill-user", "guard-nomatch"],
        [_LOGINCTL, "terminate-session", "999999"],
        [_LOGINCTL, "kill-session", "999999"],
        [_LOGINCTL, "terminate-seat", "seat-guard"],
        [_LOGINCTL, "-H", "guard-host", "disable-linger", "guard-nomatch"],
        # systemctl verbs
        *([_SYSTEMCTL, "--user", verb] for verb in (
            "exit", "isolate", "poweroff", "reboot", "halt", "kexec", "soft-reboot",
            "rescue", "emergency",
        )),
        [_SYSTEMCTL, "-M", "guard@", "--user", "exit"],
        [_SYSTEMCTL, "--message", "why", "reboot"],
        # systemctl start/stop/... of a teardown unit, one case per name
        *([_SYSTEMCTL, "--user", "start", unit] for unit in (
            "exit.target", "poweroff.target", "reboot.target", "halt.target", "kexec.target",
            "soft-reboot.target", "rescue.target", "emergency.target", "shutdown.target",
            "systemd-exit.service", "systemd-poweroff.service", "systemd-reboot.service",
            "systemd-halt.service", "systemd-kexec.service", "systemd-soft-reboot.service",
        )),
        *([_SYSTEMCTL, verb, unit] for verb, unit in (
            ("stop", "user@1000.service"), ("stop", "user@1000"), ("kill", "user@1000"),
            ("restart", "user@1000"), ("stop", "user-1000.slice"), ("stop", "user.slice"),
        )),
        [_SYSTEMCTL, "--no-block", "stop", "user@1000"],
        # a name without a unit suffix is a .service to systemctl
        *([_SYSTEMCTL, "--user", "start", unit] for unit in (
            "systemd-exit", "systemd-poweroff", "systemd-reboot", "systemd-halt",
            "systemd-kexec", "systemd-soft-reboot",
        )),
        # a short option with its value attached does not eat the verb
        [_SYSTEMCTL, "-tfoo", "start", "exit.target"],
        [_SYSTEMCTL, "-Mguard@", "--user", "exit"],
        # argv items that are not str
        [_SYSTEMCTL.encode(), b"--user", b"exit"],
        [Path(_SYSTEMCTL), "--user", "exit"],
        # wrappers and prefixes
        ["bash", "-c", f"{_LOGINCTL} disable-linger guard-nomatch"],
        ["bash", "-lc", f"true && {_SYSTEMCTL} --user exit"],
        [f"{_NO}/sudo", "-n", _SYSTEMCTL, "reboot"],
        [f"{_NO}/sudo", "-n", "-u", "root", _SYSTEMCTL, "reboot"],
        [f"{_NO}/sudo", "-nu", "root", _SYSTEMCTL, "reboot"],
        ["env", "-u", "GUARD_X", "GUARD_Y=1", _LOGINCTL, "kill-user", "guard-nomatch"],
        ["env", "-S", f"{_SYSTEMCTL} --user exit"],
        ["env", "-S", _SYSTEMCTL, "--user", "exit"],  # env appends the trailing argv
        ["timeout", "5", _SYSTEMCTL, "--user", "exit"],
        ["flock", f"{_NO}/lock", "-c", f"{_SYSTEMCTL} --user exit"],
        [f"{_NO}/runuser", "-u", "root", "--", _SYSTEMCTL, "poweroff"],
        [f"{_NO}/runuser", "root", "-c", f"{_SYSTEMCTL} poweroff"],
        [f"{_NO}/su", "-c", f"{_SYSTEMCTL} poweroff"],
        [f"{_NO}/systemd-run", "--user", "--scope", "-p", "X=1", _SYSTEMCTL, "--user", "exit"],
        [f"{_NO}/doas", "-u", "root", _SYSTEMCTL, "reboot"],
        # shell strings
        f"{_SYSTEMCTL} --user exit",
        f"true; {_SYSTEMCTL} --user stop user@1000.service",
        f"GUARD_X=1 {_SYSTEMCTL} --user exit",
        f"command {_SYSTEMCTL} --user exit",
        f"exec {_SYSTEMCTL} --user exit",
        f"{_SYSTEMCTL} --user exit>/dev/null",
        f"{_SYSTEMCTL} stop user@1000.service>/dev/null 2>&1",
    ],
)
def test_user_manager_teardown_is_blocked(cmd):
    """Turning linger off, terminating the user/session, ``systemctl exit``, or starting
    exit/poweroff targets stops ``user@UID`` (or the machine) and with it every user unit,
    the live gateway included."""
    with pytest.raises(RuntimeError, match="user service manager"):
        subprocess.run(cmd, shell=isinstance(cmd, str), check=False)


def test_user_manager_teardown_is_blocked_for_os_system():
    # os.system on purpose: the guard wraps it separately. Constant string, nonexistent binary.
    with pytest.raises(RuntimeError, match="user service manager"):
        os.system(f"{_LOGINCTL} disable-linger guard-nomatch")


@pytest.mark.parametrize(
    "cmd",
    [
        ["bash", "-c", f"{_NO}/systemctl --user is-active guard-nomatch || exit 0"],
        ["bash", "-c", f"{_NO}/systemctl status user@1000 2>/dev/null; exit 0"],
        ["bash", "-c", f"{_NO}/loginctl show-user guard-nomatch; exit 0"],
        ["bash", "-c", f"{_NO}/loginctl enable-linger guard-nomatch; exit 0"],
        ["bash", "-c", f"{_NO}/systemctl --user status exit-handler.service; exit 0"],
        ["bash", "-c", f"{_NO}/systemctl --user start guard-nomatch.service; exit 0"],
        ["bash", "-c", "echo 'loginctl disable-linger x; systemctl --user exit' >/dev/null"],
        ["bash", "-c", "grep -q 'systemctl --user exit' /dev/null; exit 0"],
    ],
)
def test_read_only_session_queries_are_not_blocked(cmd):
    """A status query, an enable, a unit merely NAMED like a verb, or text that only
    mentions a teardown command is not a teardown."""
    result = subprocess.run(cmd, capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(
    "cmd",
    [
        [f"{_NO}/logger", "-t", "guard", "ran: systemctl --user exit; loginctl disable-linger x"],
        [f"{_NO}/ssh", "guard-host", "systemctl", "--user", "exit"],
        [f"{_NO}/docker", "exec", "ctr", "loginctl", "disable-linger", "x"],
    ],
)
def test_teardown_text_in_arguments_or_remote_is_not_blocked(cmd):
    """Only the command that runs HERE counts: a log message, or a command sent over
    ssh / into a container, reaches the (nonexistent) binary instead of the guard."""
    with pytest.raises(FileNotFoundError):
        subprocess.run(cmd, check=False)


@pytest.mark.platforms("posix")
def test_killing_an_own_group_whose_leader_is_reaped_mid_check_is_not_blocked(monkeypatch):
    """A cancelled exec quick command SIGKILLs its shell, then its group, while the command's
    reading thread reaps the shell: the leader can vanish between the guard looking it up and
    walking its ancestry. That is a group the test owns, never a foreign one."""
    import signal

    import psutil

    from tests.waiting import wait_until

    leader = subprocess.Popen(["sleep", "60"], start_new_session=True)
    os.kill(leader.pid, signal.SIGKILL)
    wait_until(lambda: psutil.Process(leader.pid).status() == psutil.STATUS_ZOMBIE,
               what="the killed leader to become a zombie")
    real_ppid = psutil.Process.ppid

    def ppid_after_the_reader_reaps(self):
        if self.pid == leader.pid and leader.returncode is None:
            leader.wait()  # the reading thread wins the race
        return real_ppid(self)

    monkeypatch.setattr(psutil.Process, "ppid", ppid_after_the_reader_reaps)
    with pytest.raises(ProcessLookupError):
        os.killpg(leader.pid, signal.SIGKILL)  # windows-footgun: ok — posix-only test


@pytest.mark.platforms("posix")
def test_a_live_foreign_pid_whose_ancestor_vanishes_mid_check_is_still_blocked(monkeypatch):
    """Only the target itself vanishing makes it stale: a live foreign PID (the test runner's
    parent) stays foreign when some ancestor exits during the walk. SIGCONT, so a guard
    regression signals nothing harmful."""
    import signal

    import psutil

    foreign = os.getppid()
    real_ppid = psutil.Process.ppid

    def ppid_of_a_vanishing_ancestor(self):
        if self.pid != foreign:
            raise psutil.NoSuchProcess(self.pid)
        return real_ppid(self)

    monkeypatch.setattr(psutil.Process, "ppid", ppid_of_a_vanishing_ancestor)
    with pytest.raises(RuntimeError, match="PID is outside the test process subtree"):
        os.kill(foreign, signal.SIGCONT)


@pytest.mark.platforms("posix")
def test_a_foreign_process_on_a_reused_pid_is_still_blocked(monkeypatch):
    """psutil reports a reused PID as the target vanishing; a process living on that PID again is
    someone else's, never the stale child the guard lets through."""
    import signal

    import psutil

    foreign = os.getppid()

    def ppid_of_a_reused_pid(self):
        raise psutil.NoSuchProcess(self.pid, msg="PID has been reused")

    monkeypatch.setattr(psutil.Process, "ppid", ppid_of_a_reused_pid)
    with pytest.raises(RuntimeError, match="PID is outside the test process subtree"):
        os.kill(foreign, signal.SIGCONT)


def test_custom_home_tmpdir_is_relocated_before_pytest_uses_it(tmp_path):
    home = tmp_path / "custom-home"
    scratch = home / "cache" / "scratch"
    scratch.mkdir(parents=True)
    env = dict(os.environ, HERMES_HOME=str(home), TMPDIR=str(scratch))
    env.pop("HERMES_SCRATCH_DIR", None)
    result = subprocess.run(
        [sys.executable, "-c", "import tempfile, tests.conftest; print(tempfile.gettempdir())"],
        env=env, capture_output=True, text=True, check=True,
    )
    assert not result.stdout.strip().startswith(str(home))


def test_default_home_unmarked_tmpdir_is_relocated_before_pytest_uses_it(tmp_path):
    # Model the operator's default root with a disposable HOME, not ~/.hermes.
    operator_home = tmp_path / "operator"
    scratch = operator_home / ".hermes" / "cache" / "scratch"
    scratch.mkdir(parents=True)
    env = dict(os.environ, HOME=str(operator_home), TMPDIR=str(scratch))
    env.pop("HERMES_HOME", None)
    env.pop("HERMES_SCRATCH_DIR", None)
    result = subprocess.run(
        [sys.executable, "-c", "import tempfile, tests.conftest; print(tempfile.gettempdir())"],
        env=env, capture_output=True, text=True, check=True,
    )
    assert not result.stdout.strip().startswith(str(operator_home / ".hermes"))


def _linux_child_subreaper_flag() -> int:
    import ctypes

    val = ctypes.c_int(0)
    assert ctypes.CDLL(None, use_errno=True).prctl(
        ctypes.c_int(37), ctypes.byref(val), ctypes.c_ulong(0), ctypes.c_ulong(0), ctypes.c_ulong(0)
    ) == 0
    return val.value


@pytest.mark.platforms("linux")
def test_classic_tmux_teardown_kills_detached_home_process_inside_guard(tmp_path, monkeypatch):
    import shutil
    import signal

    import psutil

    from tests.e2e.core.cli_tmux._classic import ClassicHome, Pane, home_pids
    from tests.waiting import wait_until

    if shutil.which("tmux") is None:
        pytest.skip("needs tmux")

    ch = ClassicHome(tmp_path / "run")
    ch.hermes_home.mkdir(parents=True)
    ch.work.mkdir(parents=True)
    stop_calls: list[tuple[str, ...]] = []
    pane_code = (
        "import signal, time; "
        "signal.signal(signal.SIGHUP, signal.SIG_IGN); "  # windows-footgun: ok — Linux-only test
        "print('TMUX_CHILD_READY', flush=True); "
        "time.sleep(60)"
    )

    def _argv(*args: str) -> list[str]:
        if args[:2] == ("gateway", "stop"):
            stop_calls.append(args)
            return [sys.executable, "-c", ""]
        return [sys.executable, "-c", pane_code]

    monkeypatch.setattr(ch, "argv", _argv)
    before_subreaper = _linux_child_subreaper_flag()
    pane = Pane(ch)
    server_pid = 0
    pane_pids: set[int] = set()
    def _gone_or_zombie(pid: int) -> bool:
        try:
            return psutil.Process(pid).status() == psutil.STATUS_ZOMBIE
        except psutil.NoSuchProcess:
            return True

    try:
        try:
            pane.launch()
            wait_until(
                lambda: "TMUX_CHILD_READY" in pane.scrollback() and bool(home_pids(ch.hermes_home)),
                timeout=15.0,
                what="tmux pane child to start",
            )
            server_pid = int(pane.tmux("display-message", "-p", "#{pid}").strip())
            pane_pids = home_pids(ch.hermes_home)
        finally:
            pane.kill()
        wait_until(
            lambda: _gone_or_zombie(server_pid),
            timeout=10.0,
            what="tmux server to exit after kill-server",
        )
        assert home_pids(ch.hermes_home), "SIGHUP-ignoring pane child should still be alive for kill_home_processes"
    finally:
        ch.reap()

    assert not home_pids(ch.hermes_home)
    assert stop_calls == [("gateway", "stop", "--yes")]
    assert _linux_child_subreaper_flag() == before_subreaper
    for pid in (*pane_pids, server_pid):
        with pytest.raises(ChildProcessError):
            os.waitpid(pid, os.WNOHANG)  # windows-footgun: ok — Linux-only test
    with pytest.raises(RuntimeError, match="PID is outside the test process subtree"):
        os.kill(os.getppid(), signal.SIGCONT)


@pytest.mark.platforms("linux")
def test_adopt_tmux_orphans_keeps_double_forked_home_process_in_subtree(tmp_path):
    import signal

    import psutil

    from tests.e2e.core.cli_tmux._classic import adopt_tmux_orphans, home_pids, kill_home_processes
    from tests.waiting import wait_until

    fake_home = tmp_path / "hermes-home"
    fake_home.mkdir()
    pid_file = tmp_path / "daemon.pid"
    launcher_code = (
        "import os, pathlib, time\n"
        "os.setsid()\n"  # windows-footgun: ok — Linux-only test
        "pid = os.fork()\n"  # windows-footgun: ok — Linux-only test
        "if pid > 0:\n"
        "    os._exit(0)\n"
        f"pathlib.Path({str(pid_file)!r}).write_text(str(os.getpid()), encoding='utf-8')\n"
        "time.sleep(60)\n"
    )
    before_subreaper = _linux_child_subreaper_flag()

    with adopt_tmux_orphans():
        try:
            env = {**os.environ, "HERMES_HOME": str(fake_home)}
            subprocess.run([sys.executable, "-c", launcher_code], env=env, check=True, timeout=15)
            daemon_pid = wait_until(
                lambda: int(pid_file.read_text(encoding="utf-8-sig")) if pid_file.exists() and pid_file.read_text(encoding="utf-8-sig").strip().isdigit() else 0,
                timeout=10.0,
                what="double-forked daemon pid file",
            )
            wait_until(
                lambda: daemon_pid in home_pids(fake_home) and psutil.Process(daemon_pid).ppid() == os.getpid(),
                timeout=10.0,
                what="double-forked daemon to reparent to test process",
            )
        finally:
            kill_home_processes(fake_home)
        assert not home_pids(fake_home)
        with pytest.raises(RuntimeError, match="PID is outside the test process subtree"):
            os.kill(os.getppid(), signal.SIGCONT)

    assert _linux_child_subreaper_flag() == before_subreaper
    with pytest.raises(ChildProcessError):
        os.waitpid(daemon_pid, os.WNOHANG)  # windows-footgun: ok — Linux-only test


@pytest.mark.platforms("linux")
def test_adopt_tmux_orphans_preserves_outer_subreaper_when_nested():
    from tests.e2e.core.cli_tmux._classic import adopt_tmux_orphans

    before = _linux_child_subreaper_flag()
    with adopt_tmux_orphans():
        assert _linux_child_subreaper_flag() == 1
        with adopt_tmux_orphans():
            assert _linux_child_subreaper_flag() == 1
        assert _linux_child_subreaper_flag() == 1
    assert _linux_child_subreaper_flag() == before


@pytest.mark.platforms("linux")
@pytest.mark.parametrize("fail_on", ["get", "set_on", "set_off"])
def test_adopt_tmux_orphans_raises_oserror_on_prctl_failure(monkeypatch, fail_on):
    from tests.e2e.core.cli_tmux import _classic

    calls: list[tuple[int, int]] = []
    reaped: list[set[int]] = []

    class _FakeLibc:
        def prctl(self, op, arg2, *_rest):
            op_val = op.value
            if op_val == _classic._PR_GET_CHILD_SUBREAPER:
                calls.append((op_val, 0))
                return -1 if fail_on == "get" else 0
            arg_val = arg2.value
            calls.append((op_val, arg_val))
            if fail_on == "set_on" and arg_val == 1:
                return -1
            if fail_on == "set_off" and arg_val == 0:
                return -1
            return 0

    monkeypatch.setattr(_classic.ctypes, "CDLL", lambda *_a, **_kw: _FakeLibc())
    monkeypatch.setattr(_classic, "_reap_zombie_children", lambda exclude=frozenset(): reaped.append(set(exclude)))

    entered = False
    with pytest.raises(OSError, match="prctl"):
        with _classic.adopt_tmux_orphans():
            entered = True

    if fail_on in ("get", "set_on"):
        assert not entered
        assert not reaped
    else:
        assert entered
        assert len(reaped) == 1
    if fail_on == "get":
        assert calls == [(_classic._PR_GET_CHILD_SUBREAPER, 0)]
