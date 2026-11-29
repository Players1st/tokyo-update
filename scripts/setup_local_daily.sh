#!/bin/sh
# 自動実行専用のフォルダ（リポジトリをもう1つ clone したもの）の初期設定。そのフォルダで実行する。
#   sh scripts/setup_local_daily.sh
# 開発に使うフォルダでは実行しない（実行すると、ほとんどの操作が拒否されるようになる）。
set -eu
cd "$(dirname "$0")/.."

if [ -e .claude/settings.local.json ] && ! cmp -s scripts/local-settings.json .claude/settings.local.json; then
  echo "中止: .claude/settings.local.json がすでにあります。内容を確認してください" >&2
  exit 1
fi
python3 -m venv .venv
.venv/bin/pip install -q -r requirements.txt
mkdir -p .claude
cp scripts/local-settings.json .claude/settings.local.json
touch .daily-clone

echo "設定しました。"
if [ ! -f .env.local ]; then
  echo "このフォルダに .env.local（GEMINI_API_KEY=... の1行、chmod 600）を置いてください。"
fi
