#!/usr/bin/env python3
"""自動実行専用フォルダの PreToolUse フック。決めた操作だけを許可し、ほかはすべて拒否する。

記事を書く AI は Web の情報を読むため、Mac の中のほかのファイル、コマンド、接続サービス（メールなど）を
使えないようにする。個人設定の許可ルールがあっても、ここで拒否した操作は実行されない。
標準ライブラリのみ。判定に失敗した場合も拒否する。
"""
from __future__ import annotations

import json
import os
import sys
from urllib.parse import urlsplit

ROOT = os.path.realpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

COMMANDS = (
    ".venv/bin/python scripts/local_daily.py prepare",
    ".venv/bin/python scripts/local_daily.py publish",
)
READ_DIRS = ("content", "data", "prompts", "samples", ".github", ".work")
READ_FILES = ("CLAUDE.md",)
WRITE_DIRS = ("content/posts", ".work")
WRITE_FILES = ("data/published-topics.json",)
HARMLESS = ("WebSearch", "ToolSearch", "SubagentHandback", "TodoWrite", "TaskCreate", "TaskUpdate", "TaskList", "TaskGet")


def relative(path: str, cwd: str) -> str:
    """リポジトリ内なら相対パス、外なら空文字（シンボリックリンクはたどって判定する）。"""
    real = os.path.realpath(os.path.join(cwd, path))
    if real == ROOT:
        return "."
    if not real.startswith(ROOT + os.sep):
        return ""
    return os.path.relpath(real, ROOT).replace(os.sep, "/")


def inside(rel: str, dirs: tuple) -> bool:
    return any(rel == d or rel.startswith(d + "/") for d in dirs)


def decide(tool: str, args: dict, cwd: str) -> str:
    """許可するなら空文字、拒否するなら理由を返す。"""
    if tool in HARMLESS:
        return ""
    if tool == "Agent":
        # Web 取得が補助エージェント経由になる環境向け。補助エージェント内の操作も、このフックで判定される
        if args.get("subagent_type") == "web-fetch" and not args.get("isolation"):
            return ""
        return "使える補助エージェントは web-fetch だけです"
    if tool == "Bash":
        if args.get("command", "").strip() in COMMANDS and os.path.realpath(cwd) == ROOT:
            return ""
        return "実行できるコマンドは %s だけです（リポジトリの直下で実行する）" % " / ".join(COMMANDS)
    if tool == "WebFetch":
        u = urlsplit(args.get("url", ""))
        host = (u.hostname or "").lower()
        local = host == "localhost" or host.endswith(".local") or ":" in host or host.replace(".", "").isdigit()
        if u.scheme in ("http", "https") and "." in host and not local:
            return ""
        return "取得できるのは、公開されている Web ページだけです"
    if tool in ("Read", "Grep"):
        path = args.get("file_path" if tool == "Read" else "path", "")
        rel = relative(path, cwd) if path else ""
        if rel and (rel in READ_FILES or inside(rel, READ_DIRS)):
            return ""
        return "読めるのは %s と %s の中だけです" % (", ".join(READ_FILES), ", ".join(READ_DIRS))
    if tool == "Glob":
        pattern = args.get("pattern", "")
        if relative(args.get("path") or ".", cwd) and not pattern.startswith(("/", "~")) and ".." not in pattern:
            return ""
        return "検索できるのは、リポジトリの中だけです"
    if tool in ("Write", "Edit"):
        rel = relative(args.get("file_path", ""), cwd) if args.get("file_path") else ""
        if rel and (rel in WRITE_FILES or any(rel.startswith(d + "/") for d in WRITE_DIRS)):
            return ""
        return "書き込めるのは %s と %s だけです" % (", ".join(WRITE_DIRS), ", ".join(WRITE_FILES))
    return "このフォルダの自動実行では、%s は使えません" % tool


def main() -> int:
    try:
        data = json.load(sys.stdin)
        reason = decide(data["tool_name"], data.get("tool_input") or {}, data.get("cwd") or ROOT)
    except Exception as e:  # 判定できないときは拒否する
        reason = "操作を判定できませんでした: %s" % type(e).__name__
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": "deny" if reason else "allow",
        "permissionDecisionReason": reason or "毎朝の記事作成で使う操作",
    }}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
