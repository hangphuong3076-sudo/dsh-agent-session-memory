#!/bin/sh
# macOS / Linux: installs the newest dsh-agent-session-memory-*.tgz next to this script into DeepSeek Harness.
#   sh install-dsh.sh
# ASM_INSTALL_DSH names the dsh command when it is found neither on PATH nor in the usual places.
set -eu

here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)

dsh=${ASM_INSTALL_DSH:-}
if [ -z "$dsh" ]; then
  for candidate in "$(command -v dsh 2>/dev/null || true)" \
    "/Applications/DeepSeek Harness.app/Contents/Resources/runtime/cli/bin/dsh" \
    "$HOME/Applications/DeepSeek Harness.app/Contents/Resources/runtime/cli/bin/dsh" \
    "/opt/DeepSeek Harness/resources/runtime/cli/bin/dsh" \
    "$HOME/.local/bin/dsh"; do
    if [ -n "$candidate" ] && [ -x "$candidate" ]; then
      dsh=$candidate
      break
    fi
  done
fi
if [ -z "$dsh" ]; then
  echo '找不到 dsh 命令。请先安装 DeepSeek Harness，或用 ASM_INSTALL_DSH=/路径/dsh 指定后重试。' >&2
  exit 1
fi

archive='' newest=-1
for file in "$here"/dsh-agent-session-memory-*.tgz; do
  version=${file##*/dsh-agent-session-memory-}
  version=${version%.tgz}
  case $version in ''|*[!0-9.]*) continue ;; esac
  key=$(printf '%s\n' "$version" | awk -F. '{ printf "%d%04d%04d", $1, $2, $3 }')
  if [ "$key" -gt "$newest" ]; then
    newest=$key archive=$file
  fi
done
if [ -z "$archive" ]; then
  echo '脚本旁边没有 dsh-agent-session-memory-版本号.tgz。' >&2
  exit 1
fi

"$dsh" plugin --profile desktop add --offline "$archive"

python=${AGENT_MEMORY_PYTHON:-python3}
if ! "$python" -c 'import zstandard' >/dev/null 2>&1; then
  echo "提示：要读取 DSH 压缩保存的会话，请再运行：$python -m pip install --user zstandard msgpack markdown-it-py numpy"
fi
echo "已安装 ${archive##*/}。重启 DeepSeek Harness，点左侧「会话汇总」就能用。"
