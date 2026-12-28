"""Join the shared panel and one host shell into the client file that host loads.

python -B -X utf8 scripts/build_client.py [--check]

--check writes nothing and fails when a generated file does not match its sources.
"""
import argparse
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
# generated file, shell, line ending (client.js has always been stored with CRLF)
TARGETS = (('client.js', 'ui/dsh.js', '\r\n'), ('bohrium/client.js', 'bohrium/shell.js', '\n'))


def build(shell, newline):
    parts = [(ROOT/name).read_text(encoding='utf-8').strip('\n') for name in ('ui/panel.js', shell)]
    # Hosts put the scripts of several plugins into one page, so nothing here may become a global name.
    text = f'// 由 scripts/build_client.py 生成。请修改 ui/panel.js 或 {shell} 后重新生成，不要直接编辑本文件。\n;(() => {{\n'
    text += '\n\n'.join(parts)+'\n})()\n'
    return text.replace('\n', newline).encode()


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--check', action='store_true', help='only compare')
    check = parser.parse_args().check
    sys.stdout.reconfigure(encoding='utf-8')
    stale = []
    for name, shell, newline in TARGETS:
        if not (ROOT/shell).is_file():
            continue
        target, data = ROOT/name, build(shell, newline)
        same = target.is_file() and target.read_bytes() == data
        if not same and check:
            stale.append(name)
        elif not same:
            target.write_bytes(data)
        print(name, '需要重新生成' if name in stale else '已是最新' if same else '已生成', len(data), 'bytes')
    return 1 if stale else 0


if __name__ == '__main__':
    raise SystemExit(main())
