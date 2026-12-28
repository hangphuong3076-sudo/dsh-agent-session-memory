"""Run a command with every user directory redirected to a fresh temporary home.

python -B -X utf8 scripts/isolated.py [--log FILE] [--model DIR] [--keep] -- <command> [args...]

No path below the real user profile is readable through HOME, APPDATA or the plugin's own
variables, and every child process inherits the redirected environment.
"""
import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile
import time

ISOLATED = ('HOME', 'USERPROFILE', 'LOCALAPPDATA', 'APPDATA', 'DSH_HOME', 'AGENT_MEMORY_DIR', 'AGENT_MEMORY_USER_DIR',
            'AGENT_MEMORY_MODEL_DIR', 'AGENT_MEMORY_ZCODE_DB', 'AGENT_MEMORY_CHATGPT_EXPORTS',
            'AGENT_MEMORY_INDEX_DAYS')


def environment(home, model=None):
    env = {k: v for k, v in os.environ.items()
           if not k.upper().startswith(('AGENT_MEMORY_', 'DSH_', 'BRAIN_', 'BOHR', 'SCIX_', 'DEEPSEEK_', 'OPENAI_', 'ANTHROPIC_'))
           and k.upper() not in ('ACCESS_KEY', 'ELECTRON_RUN_AS_NODE', 'PYTHONPATH', 'PYTHONSTARTUP')}
    folders = dict(HOME=home, USERPROFILE=home, LOCALAPPDATA=home/'AppData/Local', APPDATA=home/'AppData/Roaming',
                   DSH_HOME=home/'.dsh', AGENT_MEMORY_DIR=home/'store', AGENT_MEMORY_USER_DIR=home,
                   AGENT_MEMORY_MODEL_DIR=model or home/'no-model', AGENT_MEMORY_ZCODE_DB=home/'no-zcode/db.sqlite',
                   AGENT_MEMORY_CHATGPT_EXPORTS=home/'no-exports', TEMP=home/'tmp', TMP=home/'tmp')
    for key in ('LOCALAPPDATA', 'APPDATA', 'TEMP'):
        folders[key].mkdir(parents=True, exist_ok=True)
    env.update({k: str(v) for k, v in folders.items()})
    env.update(AGENT_MEMORY_INDEX_DAYS='0', PYTHONUTF8='1', PYTHONDONTWRITEBYTECODE='1',
               PYTHONNOUSERSITE='1', PYTHONIOENCODING='utf-8')
    return env


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--log', type=Path, help='write the combined output and a .json record next to it')
    parser.add_argument('--model', type=Path, help='verified copy of the public MiniLM files for real-model tests')
    parser.add_argument('--keep', action='store_true', help='keep the temporary home for inspection')
    parser.add_argument('command', nargs=argparse.REMAINDER)
    args = parser.parse_args()
    command = args.command[1:] if args.command[:1] == ['--'] else args.command
    if not command:
        parser.error('需要在 -- 之后给出要执行的命令')
    home = Path(tempfile.mkdtemp(prefix='asm 隔离 '))
    try:
        env = environment(home, args.model and args.model.resolve(strict=True))
        started, clock = datetime.now().astimezone(), time.perf_counter()
        done = subprocess.run(command, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        seconds = round(time.perf_counter()-clock, 3)
        output = done.stdout.decode('utf-8', 'replace').replace('\r\n', '\n')
        sys.stdout.reconfigure(encoding='utf-8')
        print(output, end='')
        record = dict(command=command, cwd=os.getcwd(), started=started.isoformat(timespec='seconds'), seconds=seconds,
                      exit_code=done.returncode, python=sys.version.split()[0], platform=platform.platform(),
                      isolated={k: env[k] for k in ISOLATED}, real_model=bool(args.model))
        if args.log:
            args.log.parent.mkdir(parents=True, exist_ok=True)
            args.log.write_text(output, encoding='utf-8', newline='\n')
            args.log.with_suffix(args.log.suffix+'.json').write_text(
                json.dumps(record, ensure_ascii=False, indent=1)+'\n', encoding='utf-8', newline='\n')
        print(f"\n[isolated] exit={done.returncode} seconds={seconds}")
        return done.returncode
    finally:
        if args.keep:
            print('[isolated] kept', home)
        else:
            shutil.rmtree(home, ignore_errors=True)


if __name__ == '__main__':
    raise SystemExit(main())
