"""Normalize captured logs across PowerShell/Windows and POSIX hosts.

Usage:
  python -B -X utf8 scripts/logs.py normalize input.log [output.log] [--jsonl]

Input may be UTF-8 (with/without BOM), UTF-16 LE/BE (PowerShell 5 ``Tee-Object``), or BOM-less
UTF-16 with NUL bytes. Output is always UTF-8 without BOM and LF line endings. ``--jsonl`` also
checks that every non-empty line is one JSON object, which is the ``asm.log.v1`` contract.
"""
import argparse
import codecs
import json
from pathlib import Path
import sys


def decode(data):
    if data.startswith(codecs.BOM_UTF16_LE) or data.startswith(codecs.BOM_UTF16_BE):
        text = data.decode('utf-16')
    elif data.startswith(codecs.BOM_UTF8):
        text = data.decode('utf-8-sig')
    else:
        try:
            text = data.decode('utf-8')
        except UnicodeDecodeError:
            if data.count(b'\x00') * 3 >= len(data):
                text = data.decode('utf-16')
            else:
                raise
    return text.replace('\r\n', '\n').replace('\r', '\n')


def validate_jsonl(text):
    errors = []
    for number, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        try:
            value = json.loads(line)
        except json.JSONDecodeError as exc:
            errors.append(f'line {number}: {exc.msg}')
            continue
        if not isinstance(value, dict):
            errors.append(f'line {number}: expected a JSON object')
    return errors


def normalize_bytes(data, jsonl=False):
    text = decode(data)
    errors = validate_jsonl(text) if jsonl else []
    if errors:
        raise ValueError('; '.join(errors[:5]) + (' …' if len(errors) > 5 else ''))
    return text.encode('utf-8')


def main(argv=None):
    parser = argparse.ArgumentParser(description='Normalize UTF-16/UTF-8 captured logs to UTF-8 + LF (JSONL check optional).')
    parser.add_argument('command', choices=['normalize'])
    parser.add_argument('input', type=Path)
    parser.add_argument('output', type=Path, nargs='?')
    parser.add_argument('--jsonl', action='store_true', help='require every non-empty line to be a JSON object')
    args = parser.parse_args(argv)
    try:
        data = normalize_bytes(args.input.read_bytes(), jsonl=args.jsonl)
    except (OSError, UnicodeError, ValueError) as exc:
        print(f'logs: {exc}', file=sys.stderr)
        return 1
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_bytes(data)
    else:
        sys.stdout.buffer.write(data)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
