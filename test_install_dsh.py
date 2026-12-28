from io import BytesIO
from pathlib import Path
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest


ROOT = Path(__file__).resolve().parent
DSH = Path(os.environ.get('ASM_INSTALL_DSH', ''))
OLD_PACKAGE = Path(os.environ.get('ASM_INSTALL_013', ''))
NEW_PACKAGE = Path(os.environ.get('ASM_INSTALL_NEW', ''))


@unittest.skipUnless(sys.platform == "win32", "Windows installer integration")
class DshInstaller(unittest.TestCase):
    @unittest.skipUnless(sys.platform == "win32" and DSH.is_file() and OLD_PACKAGE.is_file() and NEW_PACKAGE.is_file(),
                         "需要本机 DSH CLI、0.13.0 离线包和本版离线包")
    def test_real_install_and_upgrade_use_only_the_isolated_home(self):
        with tempfile.TemporaryDirectory(prefix="asm-install-", dir=ROOT) as folder:
            root = Path(folder)
            package_dir = root/"安装 包"
            home = root/"隔离 DSH_HOME"
            package_dir.mkdir()
            profile = home/"profiles"/"desktop"/"package.json"
            profile.parent.mkdir(parents=True)
            host_tools = root/"host-tools"
            host_tools.mkdir()
            (host_tools/"package.json").write_text(
                '{"name":"@deepseek-ai/dsh-tools","version":"1.0.0"}', encoding="utf-8")
            relative = os.path.relpath(host_tools, profile.parent).replace("\\", "/")
            profile.write_text(json.dumps({
                "name":"dsh-desktop-profile",
                "version":"1.0.0",
                "private":True,
                "plugins":{},
                "dependencies":{"@deepseek-ai/dsh-tools":"file:"+relative},
            }), encoding="utf-8")
            installer = package_dir/"安装到 DeepSeek Harness.cmd"
            shutil.copy2(ROOT/"scripts"/"install-dsh.cmd", installer)
            old = package_dir/OLD_PACKAGE.name
            new = package_dir/NEW_PACKAGE.name
            shutil.copy2(OLD_PACKAGE, old)
            env = dict(os.environ, DSH_HOME=str(home), NPM_CONFIG_STORE_DIR=str(home/"pnpm-store"),
                       ASM_INSTALL_DSH=str(DSH), ASM_INSTALL_YES="1")

            def install(package, version):
                result = subprocess.run(
                    ["cmd.exe", "/d", "/c", str(installer)],
                    env=env,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    timeout=180,
                )
                output = result.stdout.decode(errors="replace")
                if result.returncode:
                    logs = sorted((home/"profiles"/"desktop"/".plugin-manager"/"logs").glob("operation-*/pnpm.log"))
                    if logs:
                        output += "\n" + logs[-1].read_text(encoding="utf-8", errors="replace")
                self.assertEqual(result.returncode, 0, output)
                self.assertIn(f"已安装 {version}", output)
                installed = home/"profiles"/"desktop"/"node_modules"/"dsh-agent-session-memory"/"package.json"
                self.assertEqual(json.loads(installed.read_text(encoding="utf-8"))["version"], version)
                log = ROOT/"reports"/f"install-dsh-{version}.log"
                log.parent.mkdir(parents=True, exist_ok=True)
                log.write_text(output, encoding="utf-8", newline="\n")
                return output

            self.assertIn("0.13.0", install(old, "0.13.0"))
            shutil.copy2(NEW_PACKAGE, new)
            version = NEW_PACKAGE.stem.rpartition("-")[2]
            self.assertIn(version, install(new, version))

    def test_fresh_install_and_upgrade_use_the_newest_archive_in_a_unicode_path(self):
        with tempfile.TemporaryDirectory(prefix="会话汇总 安装测试 ") as folder:
            root = Path(folder)
            package_dir = root/"安装 包"
            dsh_dir = root/"模拟 DSH"
            home = root/"隔离 DSH_HOME"
            profile = home/"profiles"/"desktop"/"package.json"
            package_dir.mkdir()
            dsh_dir.mkdir()
            profile.parent.mkdir(parents=True)
            profile.write_text('{"plugins":{}}', encoding="utf-8")

            fake = dsh_dir/"fake_dsh.py"
            fake.write_text(
                "import json, os, sys, tarfile\n"
                "from pathlib import Path\n"
                "assert sys.argv[1:6] == ['plugin', '--profile', 'desktop', 'add', '--offline']\n"
                "archive = Path(sys.argv[6])\n"
                "with tarfile.open(archive, 'r:gz') as tgz:\n"
                "    name = next(n for n in tgz.getnames() if n.endswith('/package.json') or n == 'package.json')\n"
                "    package = json.load(tgz.extractfile(name))\n"
                "path = Path(os.environ['DSH_HOME']) / 'profiles' / 'desktop' / 'package.json'\n"
                "data = json.loads(path.read_text(encoding='utf-8'))\n"
                "data.setdefault('plugins', {})['agent-session-memory'] = package['version']\n"
                "path.write_text(json.dumps(data), encoding='utf-8')\n"
                "print('Installed ' + package['version'])\n",
                encoding="utf-8",
            )
            dsh = dsh_dir/"dsh.cmd"
            dsh.write_text(
                "@echo off\r\n"
                f'"{sys.executable}" "%~dp0fake_dsh.py" %*\r\n'
                "exit /b %ERRORLEVEL%\r\n",
                encoding="ascii",
            )

            installer = package_dir/"安装到 DeepSeek Harness.cmd"
            shutil.copy2(ROOT/"scripts"/"install-dsh.cmd", installer)
            env = dict(os.environ, DSH_HOME=str(home), ASM_INSTALL_DSH=str(dsh), ASM_INSTALL_YES="1")

            def archive(version):
                path = package_dir/f"dsh-agent-session-memory-{version}.tgz"
                with tarfile.open(path, "w:gz") as tgz:
                    data = json.dumps({"name":"dsh-agent-session-memory","version":version}).encode()
                    info = tarfile.TarInfo("package/package.json")
                    info.size = len(data)
                    tgz.addfile(info, BytesIO(data))
                return path

            for version in ("0.13.0", "0.14.0"):
                archive(version)
                result = subprocess.run(
                    ["cmd.exe", "/d", "/c", str(installer)],
                    env=env,
                    input=b"\r\n",
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    timeout=60,
                )
                self.assertEqual(result.returncode, 0, result.stdout.decode(errors="replace"))
                self.assertIn(f"Installed {version}".encode(), result.stdout)
                self.assertEqual(json.loads(profile.read_text(encoding="utf-8"))["plugins"]["agent-session-memory"], version)

    def test_stderr_lines_preserve_the_dsh_exit_code(self):
        with tempfile.TemporaryDirectory(prefix="asm-install-stderr-", dir=ROOT) as folder:
            root = Path(folder)
            package_dir = root/"安装 包"
            package_dir.mkdir()
            home = root/"隔离 DSH_HOME"
            profile = home/"profiles"/"desktop"/"package.json"
            profile.parent.mkdir(parents=True)
            profile.write_text('{"plugins":{}}', encoding="utf-8")
            (package_dir/"dsh-agent-session-memory-0.14.0.tgz").write_bytes(b"fake archive")
            installer = package_dir/"安装到 DeepSeek Harness.cmd"
            shutil.copy2(ROOT/"scripts"/"install-dsh.cmd", installer)
            dsh = root/"fake-dsh.cmd"
            env = dict(os.environ, DSH_HOME=str(home), ASM_INSTALL_DSH=str(dsh), ASM_INSTALL_YES="1")

            for message, code, expected in (("WARN from pnpm", 0, "已安装 0.14.0"),
                                            ("ERROR from pnpm", 3, None)):
                dsh.write_text(f"@echo off\r\necho {message} 1>&2\r\nexit /b {code}\r\n", encoding="ascii")
                result = subprocess.run(
                    ["cmd.exe", "/d", "/c", str(installer)],
                    env=env,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    timeout=60,
                )
                output = result.stdout.decode(errors="replace")
                self.assertEqual(result.returncode, code, output)
                self.assertIn(message, output)
                if expected:
                    self.assertIn(expected, output)
                else:
                    self.assertNotIn("已安装 0.14.0", output)
