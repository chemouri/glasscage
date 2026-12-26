"""Unit and static-guard tests for .devcontainer/bin/pkexec-shim.sh."""

import os
import pathlib
import stat
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
SHIM = ROOT / ".devcontainer" / "bin" / "pkexec-shim.sh"


def _make_fake_sudo(bin_dir: pathlib.Path, log_file: pathlib.Path, auth_ok: bool = True):
    script = bin_dir / "sudo"
    auth_rc = "0" if auth_ok else "1"
    script.write_text(
        f"""#!/bin/sh
if [ "${{1:-}}" = "-n" ] && [ "${{2:-}}" = "true" ] && [ "$#" -eq 2 ]; then
  exit {auth_rc}
fi
printf 'SUDO:%s\\n' "$*" >> {str(log_file)!r}
shift
if [ "${{1:-}}" = "-u" ]; then
  # Emulate Glasscage's `(root) NOPASSWD: ALL` sudoers rule: non-root callers
  # cannot pass -u directly without hopping through root first.
  echo "sudo: a password is required" >&2
  exit 1
fi
if [ "${{1:-}}" = "sudo" ] && [ "${{2:-}}" = "-n" ] && [ "${{3:-}}" = "-u" ]; then
  shift 4
fi
exec "$@"
""",
        encoding="utf-8",
    )
    script.chmod(0o755)


def _make_fake_apt(bin_dir: pathlib.Path, name: str, log_file: pathlib.Path, update_rc: int = 0, install_rc: int = 0):
    script = bin_dir / name
    script.write_text(
        f"""#!/bin/sh
printf 'APT(%s):%s\\n' {name!r} "$*" >> {str(log_file)!r}
for arg in "$@"; do
  if [ "$arg" = "update" ]; then
    exit {update_rc}
  fi
done
exit {install_rc}
""",
        encoding="utf-8",
    )
    script.chmod(0o755)


class PkexecShimTests(unittest.TestCase):
    def _run_shim(self, args, *, lists_dir=None, auth_ok=True, apt_update_rc=0, apt_install_rc=0, extra_bins=None):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = pathlib.Path(tmp)
            bin_dir = tmp_path / "bin"
            bin_dir.mkdir()
            log_file = tmp_path / "calls.log"
            log_file.write_text("", encoding="utf-8")
            lists = pathlib.Path(lists_dir) if lists_dir is not None else (tmp_path / "lists")
            lists.mkdir(exist_ok=True)

            _make_fake_sudo(bin_dir, log_file, auth_ok=auth_ok)
            _make_fake_apt(bin_dir, "apt-get", log_file, update_rc=apt_update_rc, install_rc=apt_install_rc)
            _make_fake_apt(bin_dir, "apt", log_file, update_rc=apt_update_rc, install_rc=apt_install_rc)
            if extra_bins:
                for fname, body in extra_bins.items():
                    p = bin_dir / fname
                    p.write_text(body, encoding="utf-8")
                    p.chmod(0o755)

            env = os.environ.copy()
            env["PATH"] = f"{bin_dir}:{env.get('PATH', '')}"
            env["GLASSCAGE_APT_LISTS_DIR"] = str(lists)
            proc = subprocess.run(
                ["sh", str(SHIM), *args],
                capture_output=True,
                text=True,
                env=env,
                check=False,
            )
            calls = [ln for ln in log_file.read_text(encoding="utf-8").splitlines() if ln]
            return proc, calls

    def test_version_and_help(self):
        proc, calls = self._run_shim(["--version"])
        self.assertEqual(proc.returncode, 0)
        self.assertIn("pkexec version", proc.stdout)
        self.assertEqual(calls, [])

        proc, calls = self._run_shim(["--help"])
        self.assertEqual(proc.returncode, 0)
        self.assertIn("--user", proc.stdout)
        self.assertEqual(calls, [])

    def test_option_errors_exit_127(self):
        for bad in (
            ["--unknown-flag", "true"],
            ["--user"],
            ["--user="],
            ["--user", "root", "--user", "nobody", "id"],
            ["--user=root", "--user=nobody", "id"],
        ):
            proc, calls = self._run_shim(bad)
            self.assertEqual(proc.returncode, 127, f"expected 127 for {bad}")
            self.assertEqual(calls, [])

    def test_auth_failure_exits_127(self):
        proc, calls = self._run_shim(["id"], auth_ok=False)
        self.assertEqual(proc.returncode, 127)
        self.assertIn("authorization failed", proc.stderr)
        self.assertEqual(calls, [])

    def test_preserves_exit_code_and_pkexec_uid(self):
        proc, _ = self._run_shim(["sh", "-c", 'printf "%s" "$PKEXEC_UID"; exit 42'])
        self.assertEqual(proc.returncode, 42)
        self.assertEqual(proc.stdout, str(os.getuid()))

        proc1, _ = self._run_shim(["sh", "-c", "exit 1"])
        self.assertEqual(proc1.returncode, 1)

    def test_flags_user_and_double_dash(self):
        proc, calls = self._run_shim(
            ["--disable-internal-agent", "--keep-cwd", "--user", "nobody", "--", "sh", "-c", "echo ok"]
        )
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(proc.stdout.strip(), "ok")
        self.assertTrue(any(c.startswith("SUDO:-n sudo -n -u nobody env PKEXEC_UID=") for c in calls), calls)

        proc2, calls2 = self._run_shim(["--user=nobody", "sh", "-c", "echo ok2"])
        self.assertEqual(proc2.returncode, 0)
        self.assertEqual(proc2.stdout.strip(), "ok2")
        self.assertTrue(any(c.startswith("SUDO:-n sudo -n -u nobody env PKEXEC_UID=") for c in calls2), calls2)

    def test_apt_empty_lists_with_repo_pkg_updates_first(self):
        proc, calls = self._run_shim(
            ["apt-get", "install", "-y", "--no-upgrade", "xvfb", "xauth", "python3"]
        )
        self.assertEqual(proc.returncode, 0)
        apt_calls = [c for c in calls if c.startswith("APT(")]
        self.assertEqual(
            apt_calls,
            [
                "APT(apt-get):update",
                "APT(apt-get):install -y --no-upgrade xvfb xauth python3",
            ],
        )

    def test_apt_empty_lists_local_deb_skips_update(self):
        for deb in ("/tmp/Hopper-v6.deb", "./Hopper-v6.deb", "Hopper-v6.deb"):
            proc, calls = self._run_shim(["apt-get", "install", "-y", deb])
            self.assertEqual(proc.returncode, 0)
            apt_calls = [c for c in calls if c.startswith("APT(")]
            self.assertEqual(apt_calls, [f"APT(apt-get):install -y {deb}"], f"deb={deb}")

    def test_apt_populated_lists_skips_update(self):
        with tempfile.TemporaryDirectory() as lists:
            (pathlib.Path(lists) / "archive.ubuntu.com_ubuntu_dists_resolute_main_binary-amd64_Packages.lz4").write_text(
                "x", encoding="utf-8"
            )
            proc, calls = self._run_shim(["apt-get", "install", "-y", "xauth"], lists_dir=lists)
            self.assertEqual(proc.returncode, 0)
            apt_calls = [c for c in calls if c.startswith("APT(")]
            self.assertEqual(apt_calls, ["APT(apt-get):install -y xauth"])

    def test_apt_non_install_and_value_flags(self):
        proc, calls = self._run_shim(["apt-get", "remove", "-y", "xauth"])
        self.assertEqual(proc.returncode, 0)
        self.assertEqual([c for c in calls if c.startswith("APT(")], ["APT(apt-get):remove -y xauth"])

        proc2, calls2 = self._run_shim(
            ["apt-get", "-o", "Dpkg::Options::=--force-confold", "-t", "resolute", "install", "-y", "/tmp/pkg.deb"]
        )
        self.assertEqual(proc2.returncode, 0)
        self.assertEqual(
            [c for c in calls2 if c.startswith("APT(")],
            ["APT(apt-get):-o Dpkg::Options::=--force-confold -t resolute install -y /tmp/pkg.deb"],
        )

    def test_apt_offline_update_failure_warns_and_continues(self):
        proc, calls = self._run_shim(
            ["apt-get", "install", "-y", "xauth"],
            apt_update_rc=100,
            apt_install_rc=0,
        )
        self.assertEqual(proc.returncode, 0)
        self.assertIn("warning: apt-get update failed", proc.stderr)
        apt_calls = [c for c in calls if c.startswith("APT(")]
        self.assertEqual(apt_calls, ["APT(apt-get):update", "APT(apt-get):install -y xauth"])

    def test_dockerfile_post_install_and_xauth_wiring(self):
        mode = stat.S_IMODE(SHIM.stat().st_mode)
        self.assertEqual(mode & stat.S_ISUID, 0, "pkexec shim must never be SUID")
        self.assertNotEqual(mode & 0o111, 0, "pkexec shim must be executable")

        dockerfile = (ROOT / ".devcontainer" / "Dockerfile").read_text(encoding="utf-8")
        self.assertIn("COPY .devcontainer/bin/pkexec-shim.sh /usr/local/bin/pkexec", dockerfile)
        self.assertIn("chmod 0755 /usr/local/bin/pkexec", dockerfile)
        self.assertIn("dpkg-divert --local --rename --add /usr/bin/pkexec", dockerfile)
        self.assertIn("ln -sfn /usr/local/bin/pkexec /usr/bin/pkexec", dockerfile)
        self.assertIn("  xauth \\", dockerfile)
        # Keep the shim layer at the bottom so expensive OmniRoute/agent layers stay cached.
        self.assertGreater(
            dockerfile.index("COPY .devcontainer/bin/pkexec-shim.sh"),
            dockerfile.index("COPY .devcontainer/sentinel/bin/"),
        )

        vd_install = (ROOT / "virtual-desktop" / "bin" / "install-packages.sh").read_text(encoding="utf-8")
        self.assertIn("  xauth \\", vd_install)

        post_install = (ROOT / ".devcontainer" / "post_install.py").read_text(encoding="utf-8")
        self.assertIn("def setup_pkexec_shim():", post_install)
        self.assertIn("setup_pkexec_shim()", post_install)


if __name__ == "__main__":
    unittest.main()
