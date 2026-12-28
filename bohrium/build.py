"""Build a reproducible local SciX plugin ZIP from the shared core and the Bohrium shell."""
import argparse
import hashlib
import io
import json
from pathlib import Path
import sys
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
NAME = 'scix-agent-session-memory'
STAMP = (2026, 1, 1, 0, 0, 0)

PYTHON = ('archives.py', 'comparison.py', 'evidence.py', 'extra_sources.py', 'fetch_minilm.py', 'handoff.py',
          'index_admin.py', 'index_store.py', 'install-minilm.py', 'minilm_engine.py', 'ort_minilm.py', 'lexicon.py', 'memory.py', 'minilm.py', 'native_sources.py', 'nightly.py',
          'personal_vocab.py',
          'origins.py', 'redact.py', 'session_search.py', 'settings.py', 'statements.py', 'tfidf.py')
JS = ('host-core.js', 'log-format.js', 'model-auto.js', 'model-wake.js', 'tool-render.js', 'search-worker.js', 'night-schedule.js', 'headless.js')
BOHRIUM = ('host.js', 'client.js', 'runtime.js', 'shell.js', 'cordis.patch.yml', 'README.md')
SHARED = ('README.md', 'LICENSE', 'DICTIONARY-LICENSE.txt', 'dictionary.sqlite', 'requirements.txt', 'requirements-optional.txt',
          'aliases.example.json',
          'docs/search-flow.svg', 'locale/zh.json', 'ui/panel.js', 'ui/dsh.js')
FORBIDDEN = {'tests', 'benchmarks', 'private', 'store', '__pycache__', '.git', 'node_modules', '.venv'}


def read(path):
    return json.loads(path.read_bytes())


def save(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + '\n', encoding='utf-8', newline='\n')


def manifest():
    base = read(ROOT / 'package.json')
    return {
        'name':NAME, 'displayName':'会话汇总', 'version':base['version'], 'type':'module',
        'description':'在玻尔科学空间读取当前授权的会话，找回原话、比较方案并生成可带进下一次对话的交接草稿。',
        'keywords':['会话检索', '原话引用', '方案比较', '交接草稿', '玻尔科学空间'],
        'license':'MIT',
        'exports':{'.':'./bohrium/host.js', './client':'./bohrium/client.js', './package.json':'./package.json'},
        'peerDependencies':{'@deepseek-ai/dsh-tools':'*'},
        'dsh':{'bundle':{'patch':'./cordis.patch.yml', 'platforms':['win32']}, 'client':{'platform':'web'}},
    }


def check_client():
    sys.path.insert(0, str(ROOT / 'scripts'))
    from vendor_minilm import verify
    verify()
    from build_client import build
    expected = build('bohrium/shell.js', '\n')
    actual = (ROOT / 'bohrium' / 'client.js').read_bytes() if (ROOT / 'bohrium' / 'client.js').is_file() else b''
    if actual != expected:
        raise SystemExit('bohrium/client.js 已过期，请先运行 python -B -X utf8 scripts/build_client.py')


def entries():
    check_client()
    files = {f:ROOT / f for f in (*PYTHON, *JS, *SHARED)}
    files.update({f'bohrium/{f}':HERE / f for f in BOHRIUM})
    files['cordis.patch.yml'] = HERE / 'cordis.patch.yml'
    skill = 'skills/session-brief/SKILL.md'
    files[skill] = ROOT / skill
    files.update({path.relative_to(ROOT).as_posix():path for path in (ROOT / 'vendor').rglob('*') if path.is_file()})
    result = {}
    for name, path in sorted(files.items()):
        parts = set(Path(name).parts)
        if parts & FORBIDDEN or path.is_symlink() or not path.is_file():
            raise ValueError(f'不允许打包或文件缺失：{name}')
        result[name] = path.read_bytes()
    result['package.json'] = (json.dumps(manifest(), ensure_ascii=False, indent=2) + '\n').encode('utf-8')
    return dict(sorted(result.items()))


def write_archive(target, content):
    with ZipFile(target, 'w', compression=ZIP_DEFLATED) as archive:
        for name, data in sorted(content.items()):
            entry = ZipInfo(name, STAMP)
            entry.create_system = 3
            entry.external_attr = 0o100644 << 16
            archive.writestr(entry, data, compress_type=ZIP_DEFLATED, compresslevel=6)


def compact_dependencies(content):
    # zipimport supports the pure Python modules. Keep native Windows extensions on disk.
    prefix = 'vendor/common/'
    common = {k[len(prefix):]:v for k,v in content.items() if k.startswith(prefix)}
    required = {'markdown_it/__init__.py', 'mdurl/__init__.py', 'markdown_it/LICENSE',
                'markdown_it/LICENSE.markdown-it', 'mdurl/LICENSE'}
    if not required <= common.keys() or any(not (k.endswith('.py') or Path(k).name.startswith('LICENSE')) for k in common):
        raise ValueError('请核对纯 Python 依赖和许可证')
    buf = io.BytesIO()
    write_archive(buf, common)
    result = {k:v for k,v in content.items() if not k.startswith(prefix)}
    result['vendor/common.zip'] = buf.getvalue()
    # Adapt only the staged Bohrium entry. DSH and the source tree use the directory.
    source = result['memory.py']
    newline = b'\r\n' if b'\r\n' in source else b'\n'
    before = b"_common=_vendor/'common'" + newline + b'if _common.is_dir()'
    after = b"_common=_vendor/'common.zip'" + newline + b'if _common.is_file()'
    if source.count(before) != 1:
        raise ValueError('memory.py 的依赖入口已变化，请重新核对打包规则')
    result['memory.py'] = source.replace(before, after)
    return result


def build(output, compact=False):
    content = entries()
    if len(content) >= 10000 or sum(map(len, content.values())) >= 128 * 1024 * 1024:
        raise ValueError('插件包超出大小限制')
    output.mkdir(parents=True, exist_ok=True)
    info = read(ROOT / 'package.json')
    target = output / f"{NAME}-{info['version']}-win-x64.zip"
    if compact:
        if target.exists() or (output / 'bohrium-build.json').exists():
            raise FileExistsError('请使用新的输出目录，避免覆盖已有安装包')
        content = compact_dependencies(content)
    write_archive(target, content)
    with ZipFile(target) as archive:
        if archive.testzip() is not None or 'package.json' not in archive.namelist():
            raise ValueError('ZIP 校验失败')
        names = archive.namelist()
        if any(set(Path(name).parts) & FORBIDDEN for name in names):
            raise ValueError('ZIP 含有禁止打包的文件')
    result = dict(archive=target.name, size=target.stat().st_size, sha256=hashlib.sha256(target.read_bytes()).hexdigest(),
                  files=len(content), name=NAME, version=info['version'])
    save(output / 'bohrium-build.json', result)
    return result


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--compact', action='store_true', help='将纯 Python 依赖合并为 common.zip，单独输出')
    parser.add_argument('--output', type=Path, help='输出目录，默认在 artifacts 下按打包方式分开存放')
    args = parser.parse_args()
    output = args.output or ROOT.parent / 'artifacts' / ('bohrium-compact' if args.compact else 'bohrium')
    print(json.dumps(build(output.resolve(), compact=args.compact), ensure_ascii=False))
