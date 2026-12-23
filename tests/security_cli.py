"""Regression checks for release authentication, MOTD and terminal output."""

import fcntl
import json
import os
from pathlib import Path
import pty
import re
import shlex
import shutil
import socket
import subprocess
import tempfile
import termios
import unittest

ROOT = Path(__file__).resolve().parents[1]


class SecurityTests(unittest.TestCase):
    def setUp(self):
        self.temp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.home = self.temp / "home"
        self.home.mkdir()
        self.bin = self.temp / "bin"
        self.bin.mkdir()
        self.env = {
            "PATH": f"{self.bin}:{os.environ['PATH']}", "HOME": str(self.home),
            "AMBERCLI_NO_UPDATE_CHECK": "1", "AMBERCLI_PREFIX": str(self.temp / "prefix"),
            "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null",
            "LC_ALL": "C.UTF-8",
        }
        self.installed = self.temp / "prefix/lib/amber"
        self.links = self.temp / "prefix/bin"
        self.marker = self.home / ".config/amber/motd.installed"

    def cli(self, *args, input=None, cwd=ROOT, expected=0, extra_env=None):
        result = subprocess.run(args, cwd=cwd, env=self.env | (extra_env or {}), input=input,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15)
        self.assertEqual(result.returncode, expected, result.stderr.decode(errors="replace"))
        return result

    def shim(self, name, source):
        script = self.bin / name
        script.write_text(source)
        script.chmod(0o700)

    def release(self, signed=True, tagged=True):
        repo = self.temp / "origin"
        repo.mkdir()
        for name in ("amber", "lib", "install", "motd", "terminal-text"):
            shutil.copy2(ROOT / name, repo / name)
        shutil.copytree(ROOT / "tools", repo / "tools")
        shutil.copytree(ROOT / "prompts", repo / "prompts")

        keyring = self.temp / "gnupg"
        keyring.mkdir(mode=0o700)
        self.env["GNUPGHOME"] = str(keyring)
        self.addCleanup(subprocess.run, ["gpgconf", "--homedir", str(keyring), "--kill", "gpg-agent"],
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.cli("gpg", "--batch", "--pinentry-mode", "loopback", "--passphrase", "",
                 "--quick-generate-key", "Amber test <test@example.invalid>", "ed25519", "sign", "0")
        keys = self.cli("gpg", "--batch", "--with-colons", "--fingerprint").stdout.decode()
        pin = next(row.split(":")[9] for row in keys.splitlines() if row.startswith("fpr:"))
        armored = self.cli("gpg", "--armor", "--export", pin).stdout.decode().strip()

        bootstrap = repo / "install"
        script = bootstrap.read_text()
        script = re.sub(r'AMBERCLI_SIGNING_FPR="[A-F0-9]+"', f'AMBERCLI_SIGNING_FPR="{pin}"', script)
        script = re.sub(r"-----BEGIN PGP PUBLIC KEY BLOCK-----.*?-----END PGP PUBLIC KEY BLOCK-----",
                        armored, script, flags=re.S)
        script = script.replace("https://github.com/purpleempress/amber-cli.git", repo.as_uri())
        bootstrap.write_text(script)

        self.git(repo, "init", "-q", "-b", "main")
        self.git(repo, "config", "user.name", "Amber test")
        self.git(repo, "config", "user.email", "test@example.invalid")
        self.git(repo, "config", "user.signingkey", pin)
        self.git(repo, "add", ".")
        self.git(repo, "commit", "-qm", "fixture", *(["-S"] if signed else []))
        if tagged:
            self.git(repo, "tag", "-sm", "release", "v1.0.0")
        return repo, bootstrap

    def git(self, repo, *args, **kwargs):
        return self.cli("git", *args, cwd=repo, **kwargs).stdout.strip()

    def test_unsigned_bootstrap_stops_before_loading_lib(self):
        repo, bootstrap = self.release(signed=False, tagged=False)
        (repo / "lib").write_text("this file is not Bash syntax (\n")
        self.git(repo, "commit", "-qam", "unsigned revision")
        result = self.cli("bash", bootstrap, expected=1)
        self.assertIn(b"signature verification failed", result.stderr)
        self.assertNotIn(b"syntax error", result.stderr)
        self.assertFalse(self.installed.exists())
        self.assertFalse(self.links.exists())

    def test_signed_tag_is_installed_even_with_same_named_default_branch(self):
        repo, bootstrap = self.release()
        signed_commit = self.git(repo, "rev-parse", "refs/tags/v1.0.0^{commit}")
        self.git(repo, "switch", "-qc", "v1.0.0")
        (repo / "lib").write_text("this file is not Bash syntax (\n")
        self.git(repo, "commit", "-qam", "different branch revision")
        self.cli("bash", input=bootstrap.read_bytes())
        self.assertEqual(self.git(self.installed, "rev-parse", "HEAD"), signed_commit)
        self.assertTrue((self.links / "ask").is_symlink())
        # Tools come from the tools/ folder: a local executable is linked, a
        # link to a tool that no longer exists is removed, and a symlink in
        # tools/ is never treated as a tool.
        extra_tool = self.installed / "tools/local-extra"
        extra_tool.write_text("#!/bin/sh\nprintf 'local only\\n'\n")
        extra_tool.chmod(0o755)
        (self.installed / "tools/sneaky").symlink_to("/bin/sh")
        (self.links / "gone").symlink_to(self.installed / "tools/gone")
        self.cli(self.links / "amber", "update")
        self.assertEqual(os.readlink(self.links / "local-extra"), str(extra_tool))
        self.assertEqual(self.cli(self.links / "amber", "local-extra").stdout, b"local only\n")
        self.assertFalse((self.links / "gone").is_symlink())
        self.assertFalse((self.links / "sneaky").exists())
        self.cli(self.links / "amber", "sneaky", expected=1)

    def test_updates_use_the_exact_signed_commit_and_refuse_unsigned_tip(self):
        repo, bootstrap = self.release(tagged=False)
        self.cli("sh", bootstrap)
        self.git(repo, "commit", "-qS", "--allow-empty", "-m", "signed update")
        signed = self.git(repo, "rev-parse", "HEAD")
        self.cli(self.links / "amber", "update", "--edge")
        self.assertEqual(self.git(self.installed, "rev-parse", "HEAD"), signed)
        self.git(repo, "commit", "-q", "--allow-empty", "-m", "unsigned update")
        self.assertIn(b"signature verification failed",
                      self.cli(self.links / "amber", "update", expected=1).stderr)
        self.assertEqual(self.git(self.installed, "rev-parse", "HEAD"), signed)

    def motd_sudo_shim(self):
        # Run the production privileged script against an isolated etc tree.
        # Map only its fixed parent and expected UID to this test fixture.
        etc = self.temp / "etc"
        etc.mkdir(mode=0o755)
        (etc / "update-motd.d").mkdir(mode=0o755)
        self.shim("sudo", f"""#!/usr/bin/env python3
import os, sys
_, delimiter, shell, flag, program, name, operation, mode = sys.argv
assert (delimiter, shell, flag, name) == ("--", "/bin/sh", "-c", "amber-motd")
program = program.replace("/etc", {str(etc)!r}).replace(')" = 0 ]', f')" = {{os.getuid()}} ]')
os.execv(shell, [shell, flag, program, name, operation, mode])
""")
        self.marker.parent.mkdir(parents=True, exist_ok=True)
        return etc

    def test_dynamic_refresh_uses_signed_blob_and_rejects_unsafe_state(self):
        repo, bootstrap = self.release()
        self.cli(bootstrap)
        etc = self.motd_sudo_shim()
        target = etc / "update-motd.d/00-amber"
        target.write_bytes(b"previous MOTD\n")
        target.chmod(0o755)
        self.marker.write_text("/etc/update-motd.d/00-amber\n")
        original = (repo / "motd").read_bytes()
        self.cli(self.links / "amber", "update")
        self.assertEqual(target.read_bytes(), original)

        # A hidden worktree modification must block update. An explicit MOTD
        # install independently verifies HEAD and reads its signed blob.
        self.git(self.installed, "update-index", "--assume-unchanged", "motd")
        (self.installed / "motd").write_bytes(b"local draft\n")
        refused = self.cli(self.links / "amber", "update", expected=1)
        self.assertIn(b"working file differs from Git: motd", refused.stderr)
        if Path("/etc/update-motd.d").is_dir() and shutil.which("script"):
            target.write_bytes(b"previous MOTD\n")
            install = shlex.quote(str(self.links / "amber")) + " install-motd"
            self.cli("script", "-qefc", install, "/dev/null", input=b"y\n")
            self.assertEqual(target.read_bytes(), original)
        self.git(self.installed, "update-index", "--no-assume-unchanged", "motd")
        self.git(self.installed, "checkout", "--", "motd")

        untouched = etc / "untouched"
        untouched.write_bytes(b"keep\n")
        target.unlink()
        target.symlink_to(untouched)
        failed = self.cli(self.links / "amber", "update")
        self.assertIn(b"unsafe destination", failed.stderr)
        self.assertEqual(untouched.read_bytes(), b"keep\n")
        self.marker.write_text("/etc/update-motd.d/../update-motd.d/00-amber\n")
        self.cli(self.links / "amber", "uninstall-motd")
        self.assertTrue(target.is_symlink())

    def test_static_uninstall_uses_root_backup_and_ignores_legacy_marker_path(self):
        etc = self.motd_sudo_shim()
        current = etc / "motd"
        current.write_bytes(b"current\n")
        current.chmod(0o644)
        state = etc / ".amber-motd"
        state.mkdir(mode=0o700)
        backup = state / "original"
        backup.write_bytes(b"original\n")
        backup.chmod(0o644)
        unrelated = etc / "unrelated"
        unrelated.write_bytes(b"unrelated\n")
        self.marker.write_text(f"/etc/motd\n{unrelated}\n")
        self.cli(ROOT / "amber", "uninstall-motd")
        self.assertEqual(current.read_bytes(), b"original\n")
        self.assertEqual(unrelated.read_bytes(), b"unrelated\n")
        self.assertFalse(state.exists())

    def test_prompt_escapes_controls_and_preserves_home_and_unicode(self):
        directory = self.home / "日本語\x1b\x7f\u009b\n"
        directory.mkdir()
        commands = [
            ("bash", "-c", 'source "$1"; _prompt_context; printf "%s" "${PS1@P}"',
             "bash", ROOT / "prompts/prompt.bash"),
        ]
        if shutil.which("fish"):
            path = shlex.quote(str(ROOT / "prompts/prompt.fish"))
            commands.append(("fish", "--no-config", "-c", f"set -gx HOME {self.home}; source {path}; fish_prompt"))
        for command in commands:
            with self.subTest(shell=command[0]):
                output = self.cli(*command, cwd=directory).stdout
                self.assertIn("~/日本語[control][control][control][control]".encode(), output)
                self.assertIn(b"\x1b[38;5;", output)

    def test_terminal_filter_preserves_utf8_and_only_allowed_line_breaks(self):
        data = "€ 日本語 🦉\n".encode() + b"\x00\x1b\x7f\x80\xc2\x9f"
        multiline = self.cli(ROOT / "terminal-text", "--multiline", input=data).stdout
        field = self.cli(ROOT / "terminal-text", input=data).stdout
        self.assertEqual(multiline, "€ 日本語 🦉\n".encode() + b"[control]" * 5)
        self.assertEqual(field, "€ 日本語 🦉".encode() + b"[control]" * 6)

    def test_prs_uses_stdin_for_token_and_filters_remote_fields(self):
        self.shim("curl", """#!/usr/bin/env python3
import json, sys
assert sys.argv[1] == "-q"
assert "fixture-github-token" not in " ".join(sys.argv)
assert sys.stdin.read() == "Authorization: Bearer fixture-github-token\\n"
print(json.dumps({"items": [{"number": 123, "draft": False, "title": "café\\x1b\\u009b",
    "repository_url": "https://api.github.com/repos/example/repo"}]}))
""")
        result = self.cli(ROOT / "tools/prs", extra_env={"GITHUB_TOKEN": "fixture-github-token"})
        self.assertIn("café[control][control]".encode(), result.stdout)
        self.assertNotIn(b"\x1b", result.stdout)

    def test_weather_and_dictionary_filter_remote_fields(self):
        self.shim("curl", """#!/usr/bin/env python3
import json, sys
field = "café\\x1b\\u009b"
args = " ".join(sys.argv)
if "dictionaryapi.dev" in args:
    response = [{"word": field, "meanings": [{"partOfSpeech": "noun",
        "definitions": [{"definition": field}], "synonyms": [field]}]}]
elif "geocoding-api.open-meteo.com" in args:
    response = {"results": [{"name": field, "latitude": 51, "longitude": 0}]}
else:
    response = {"current": {"temperature_2m": 15, "apparent_temperature": 14,
        "relative_humidity_2m": 70, "wind_speed_10m": 5, "weather_code": 0}, "daily": {"time": []}}
print(json.dumps(response))
""")
        forecast = self.cli(ROOT / "tools/wx", "fixture").stdout
        definition = self.cli(ROOT / "tools/define", "fixture").stdout
        safe = "café[control][control]".encode()
        self.assertIn(safe, forecast)
        self.assertIn(b"clear sky", forecast)
        self.assertEqual(definition.count(safe), 3)

    def sudo_shim(self):
        # Record how the installer re-runs itself instead of escalating.
        record = self.temp / "sudo-args"
        self.shim("sudo", f"""#!/usr/bin/env python3
import json, sys
open({str(record)!r}, "w").write(json.dumps(sys.argv[1:]))
""")
        return record

    def test_system_flag_without_root_reruns_installer_with_sudo(self):
        _, bootstrap = self.release()
        record = self.sudo_shim()
        del self.env["AMBERCLI_PREFIX"]
        result = self.cli("bash", bootstrap, "--system", input=b"")
        self.assertIn(b"re-running with sudo", result.stderr)
        self.assertEqual(json.loads(record.read_text()),
                         ["--", "bash", str(bootstrap), "--system", "--system"])
        self.assertFalse((self.home / ".local/share/amber").exists())

    def test_install_prompt_answer_yes_reruns_installer_with_sudo(self):
        _, bootstrap = self.release()
        record = self.sudo_shim()
        del self.env["AMBERCLI_PREFIX"]
        master, slave = pty.openpty()

        def controlling_terminal():
            os.setsid()
            fcntl.ioctl(slave, termios.TIOCSCTTY, 0)

        with subprocess.Popen(["bash", bootstrap], env=self.env, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              preexec_fn=controlling_terminal, pass_fds=(slave,)) as process:
            os.close(slave)
            os.write(master, b"y\n")
            _, stderr = process.communicate(timeout=15)
        os.close(master)
        self.assertEqual(process.returncode, 0, stderr.decode(errors="replace"))
        self.assertIn(b"Install amber system-wide for all users?", stderr)
        self.assertEqual(json.loads(record.read_text()), ["--", "bash", str(bootstrap), "--system"])

    def test_install_without_terminal_or_root_defaults_to_per_user(self):
        _, bootstrap = self.release()
        record = self.sudo_shim()
        del self.env["AMBERCLI_PREFIX"]
        result = subprocess.run(["bash", bootstrap], env=self.env, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15,
                                start_new_session=True)
        self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace"))
        self.assertNotIn(b"system-wide", result.stderr)
        self.assertFalse(record.exists())
        self.assertTrue((self.home / ".local/share/amber/amber").is_file())
        self.assertTrue((self.home / ".local/bin/ask").is_symlink())

    def test_ports_filters_by_port_and_by_unix_socket(self):
        sockets = self.temp / "run dir"
        sockets.mkdir()
        bound = []
        for name in ("app.sock", "other.sock"):
            server = socket.socket(socket.AF_UNIX)
            self.addCleanup(server.close)
            server.bind(str(sockets / name))
            bound.append(sockets / name)
        (self.temp / "link").symlink_to(sockets)
        self.shim("ss", f"""#!/bin/sh
case "$*" in
    *-tulnp*) cat <<'EOF'
tcp   LISTEN 0 4096   0.0.0.0:22     0.0.0.0:* users:(("sshd",pid=10,fd=3))
tcp   LISTEN 0 4096   127.0.0.1:2222 0.0.0.0:*
udp   UNCONN 0 0      [::]:22        [::]:*
EOF
    ;;
    *-xlnp*) cat <<'EOF'
u_str LISTEN 0 4096   {bound[0]} 1001 * 0 users:(("app",pid=20,fd=4))
u_str LISTEN 0 4096   {bound[1]} 1002   * 0
u_str LISTEN 0 4096   @abstract-name 1003 * 0 users:(("abs",pid=30,fd=5))
EOF
    ;;
esac
""")
        ports = ROOT / "tools/ports"
        by_port = self.cli(ports, "22").stdout.decode()
        self.assertIn("listening on port 22", by_port)
        self.assertIn("0.0.0.0:22", by_port)
        self.assertIn("sshd/10", by_port)
        self.assertIn("[::]:22", by_port)
        self.assertNotIn("2222", by_port)

        for spelling in (bound[0], self.temp / "link/app.sock"):
            with self.subTest(spelling=spelling):
                out = self.cli(ports, str(spelling)).stdout.decode()
                self.assertIn(f"{bound[0]} ", out)
                self.assertIn("app/20", out)
                self.assertNotIn("other.sock", out)
        self.assertIn("abs/30", self.cli(ports, "@abstract-name").stdout.decode())

        self.assertIn(b"nothing listening on port 8080", self.cli(ports, "8080", expected=1).stdout)
        self.assertIn(b"not a unix socket", self.cli(ports, str(self.temp / "link"), expected=1).stderr)
        self.assertIn(b"not a port number", self.cli(ports, "70000", expected=1).stderr)

    def test_update_notice_only_offers_newer_releases(self):
        cache = self.home / ".cache/amber"
        cache.mkdir(parents=True)
        (cache / "last_check").touch()  # recent, so no network refresh
        master, slave = pty.openpty()  # the check only runs with a terminal stdout
        self.addCleanup(os.close, master)
        self.addCleanup(os.close, slave)
        for current, latest, offered in (
            ("v2.0.0", "v1.0.2", False), ("v2.0.0", "v2.0.0", False),
            ("v2.0.0-1-gabc1234", "v2.0.0", False), ("v2.0.0", "v2.0.1", True),
            ("v2.9.0", "v2.10.0", True),
        ):
            with self.subTest(current=current, latest=latest):
                (cache / "latest").write_text(latest + "\n")
                result = subprocess.run(
                    ["bash", "-euc", '. "$1"; ambercli_version() { echo "$FAKE_VERSION"; }; ambercli_check_update',
                     "test", str(ROOT / "lib")],
                    env=self.env | {"AMBERCLI_NO_UPDATE_CHECK": "0", "FAKE_VERSION": current},
                    stdout=slave, stderr=subprocess.PIPE, timeout=15)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(b"update available" in result.stderr, offered, result.stderr)

    def test_another_users_checkout_still_lists_and_runs_tools(self):
        # A system install is owned by root; Git rejects such repositories
        # unless the caller trusts the path.
        env = {"GIT_TEST_ASSUME_DIFFERENT_OWNER": "1"}
        listing = self.cli(ROOT / "amber", "list", extra_env=env).stdout
        self.assertIn(b"  ask\n", listing)
        self.assertNotEqual(self.cli(ROOT / "amber", "version", extra_env=env).stdout, b"unknown\n")
        self.assertIn(b"Usage", self.cli(ROOT / "amber", "ask", "--help", extra_env=env).stdout)


if __name__ == "__main__":
    unittest.main()
