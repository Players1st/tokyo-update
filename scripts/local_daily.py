#!/usr/bin/env python3
"""Mac の Claude アプリで動かす、毎朝の記事作成の前後の工程。標準ライブラリのみ（画像生成は別スクリプト）。

Git の worktree の中でだけ動く（開発中の作業フォルダは変更しない）。使い方は `.github/local-daily-task.md`。

  python3 scripts/local_daily.py prepare   # worktree を最新の main にして、今日の指定を出力する
  python3 scripts/local_daily.py publish   # サムネ・機械チェック・プルリクエスト

publish --dry-run は、画像生成・push・PR 作成をせずに、手前の確認だけを行う（動作確認用）。

GEMINI_API_KEY は、元の作業フォルダの .env.local から読み、画像生成の工程にだけ渡す（出力しない）。
画像生成には、元の作業フォルダの .venv（Pillow）を使う。
GEMINI_IMAGE_MODEL は GitHub の Variables から読む。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORK = ROOT / ".work"
TOPICS = "data/published-topics.json"
JST = timezone(timedelta(hours=9))
CLEANUP_MIN_AGE_HOURS = 24
SLUG = re.compile(r"\d{4}-\d{2}-\d{2}-[a-z0-9]+(-[a-z0-9]+)*")


class Stop(Exception):
    pass


def run(*cmd: str, check: bool = True, env: dict = None) -> subprocess.CompletedProcess:
    p = subprocess.run(cmd, cwd=str(ROOT), env=env, capture_output=True, text=True)
    if check and p.returncode != 0:
        raise Stop("コマンドが失敗しました: %s\n%s%s" % (" ".join(cmd[:3]), p.stdout, p.stderr))
    return p


def script(name: str, *args: str, check: bool = True, env: dict = None,
           python: str = sys.executable) -> subprocess.CompletedProcess:
    return run(python, str(ROOT / "scripts" / name), *args, check=check, env=env)


def git_dirs() -> tuple:
    """(この作業フォルダの Git ディレクトリ, 共通の Git ディレクトリ)。worktree では2つが異なる。"""
    out = run("git", "rev-parse", "--git-dir", "--git-common-dir").stdout.splitlines()
    return tuple((ROOT / p).resolve() for p in out)


def main_root() -> Path:
    """元の作業フォルダ（.env.local と .venv がある場所）。"""
    return git_dirs()[1].parent


def require_worktree() -> None:
    own, common = git_dirs()
    if own == common:
        raise Stop("開発用の作業フォルダでは実行しません。Claude アプリのタスクで Worktree をオンにしてください")


def changed_files() -> list:
    """(状態, パス) の一覧。Git が無視するファイル（.work など）は含まない。"""
    out = run("git", "status", "--porcelain", "-z", "--untracked-files=all", "--no-renames").stdout
    return [(e[:2], e[3:]) for e in out.split("\0") if e]


def sync_main() -> None:
    """worktree を、最新の main の内容にする（ブランチは作らない）。"""
    if changed_files():
        raise Stop("この worktree に未コミットの変更が残っています。確認してください: " + str(ROOT))
    run("git", "fetch", "-q", "origin", "main")
    run("git", "switch", "-q", "--detach", "origin/main")


def worktrees() -> list:
    """(パス, HEAD, ブランチ名 or None, ロック中か) の一覧。"""
    out = run("git", "worktree", "list", "--porcelain").stdout
    found = []
    for block in out.strip().split("\n\n"):
        info = {}
        for line in block.splitlines():
            key, _, value = line.partition(" ")
            info[key] = value
        if "worktree" in info:
            branch = info.get("branch", "").replace("refs/heads/", "") or None
            found.append((Path(info["worktree"]), info.get("HEAD", ""), branch, "locked" in info))
    return found


def merged_into_main(commit: str) -> bool:
    return run("git", "merge-base", "--is-ancestor", commit, "origin/main", check=False).returncode == 0


def removable(path: Path, min_age_hours: float) -> str:
    """片付けてよい worktree なら空文字、だめなら理由を返す。"""
    try:
        st = path.stat()
    except OSError:
        return "フォルダがありません"
    age = (datetime.now().timestamp() - getattr(st, "st_birthtime", st.st_mtime)) / 3600
    if age < min_age_hours:
        return "作成から%d時間未満" % min_age_hours
    p = run("git", "-C", str(path), "status", "--porcelain", "--untracked-files=all", "--ignored", check=False)
    if p.returncode != 0:
        return "状態を確認できません"
    for line in p.stdout.splitlines():
        if not line.startswith("!! .work/"):  # 実行時の作業用ファイル（.work/）だけは、無視してよい
            return "変更が残っています"
    return ""


def cleanup(min_age_hours: float = CLEANUP_MIN_AGE_HOURS) -> list:
    """古い worktree と、main に取り込み済みの claude/ ブランチを片付ける。失敗しても止めない。"""
    notes = []
    try:
        run("git", "worktree", "prune")
        run("git", "fetch", "-q", "--prune", "origin")
        base = (main_root() / ".claude" / "worktrees").resolve()
        for path, head, branch, locked in worktrees():
            path = path.resolve()
            if path == ROOT or base not in path.parents or locked:
                continue
            if not head or not merged_into_main(head):
                continue
            if removable(path, min_age_hours):
                continue
            if run("git", "worktree", "remove", "--force", str(path), check=False).returncode == 0:
                notes.append("worktree を削除: " + path.name)
        in_use = {b for _, _, b, _ in worktrees() if b}
        for name in run("git", "for-each-ref", "--format=%(refname:short)", "refs/heads/claude/").stdout.split():
            if name not in in_use and merged_into_main(name):
                if run("git", "branch", "-D", name, check=False).returncode == 0:
                    notes.append("ブランチを削除: " + name)
    except (Stop, OSError) as e:
        notes.append("片付けを中断しました: %s" % str(e).splitlines()[0])
    return notes


def existing_today(today: str) -> str:
    """今日の記事がすでにある場合は、その理由を返す。"""
    prs = json.loads(run("gh", "pr", "list", "--state", "open", "--limit", "100", "--json", "number,headRefName").stdout)
    for pr in prs:
        if pr["headRefName"].startswith("daily/%s-" % today):
            return "今日の記事の PR（#%s）がすでに開いています" % pr["number"]
    topics = json.loads((ROOT / TOPICS).read_text(encoding="utf-8"))
    if any(t.get("date") == today for t in topics):
        return "今日の記事は、すでに公開されています"
    return ""


def prepare() -> int:
    sync_main()
    code = prepare_today()
    for note in cleanup():  # 片付けの結果は、最後に出力する（先頭の SKIP: などの判定を邪魔しない）
        print("片付け: " + note)
    return code


def prepare_today() -> int:
    now = datetime.now(JST)
    today = now.strftime("%Y-%m-%d")
    reason = existing_today(today)
    if reason:
        print("SKIP: " + reason)
        return 0
    shutil.rmtree(WORK, ignore_errors=True)
    (WORK / "thumbnails").mkdir(parents=True)
    hint = script("pick_ward.py").stdout.strip()
    print("- 今日の日付と時刻: %s (JST)（日付は %s）" % (now.strftime("%Y-%m-%d %H:%M"), today))
    print("- 作る記事の本数: 1")
    print("- 区やテーマの指定: " + hint)
    return 0


def load_slugs() -> tuple:
    path = WORK / "result.json"
    if not path.is_file():
        raise Stop("記事生成の結果（.work/result.json）がありません")
    result = json.loads(path.read_text(encoding="utf-8"))
    slugs = [a.get("slug", "") for a in result.get("articles", [])]
    for s in slugs:
        if not SLUG.fullmatch(s):
            raise Stop("スラッグの形式が違います: %r" % s)
    return slugs, result.get("skipped_reason", "")


def check_changes(slugs: list) -> None:
    """新しい記事フォルダと題材の記録以外が変わっていたら、PR を作らない。"""
    prefixes = tuple("content/posts/%s/" % s for s in slugs)
    for status, path in changed_files():
        if status == "??" and path.startswith(prefixes):
            continue
        if status.strip() == "M" and path == TOPICS:
            continue
        raise Stop("想定外の変更があるため、中止しました: %s %s" % (status, path))
    for s in slugs:
        if not (ROOT / "content" / "posts" / s / "index.md").is_file():
            raise Stop("記事がありません: " + s)


def read_env_key(name: str) -> str:
    path = main_root() / ".env.local"
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            m = re.match(r"\s*(?:export\s+)?%s\s*=\s*(.*)$" % name, line)
            if m:
                return m.group(1).strip().strip("\"'")
    return ""


def thumbnails(slugs: list) -> None:
    """失敗しても、記事だけの PR は出す（PR 本文に「画像なし」と書かれる）。"""
    key = read_env_key("GEMINI_API_KEY")
    model = run("gh", "variable", "get", "GEMINI_IMAGE_MODEL", check=False).stdout.strip()
    if not key or not model:
        print("警告: GEMINI_API_KEY（.env.local）か GEMINI_IMAGE_MODEL（GitHub の Variables）がなく、画像を作れません")
        return
    python = main_root() / ".venv" / "bin" / "python"
    if not python.is_file():
        print("警告: %s がなく、画像を作れません" % python)
        return
    env = dict(os.environ, GEMINI_API_KEY=key, GEMINI_IMAGE_MODEL=model)
    for slug in slugs:
        spec = WORK / "thumbnails" / (slug + ".yaml")
        # YAML の保存先が、この記事以外を指していないことを確かめる
        found = re.findall(r"^filename\s*:\s*[\"']?([^\"'\s#]+)", spec.read_text(encoding="utf-8"), flags=re.M) if spec.is_file() else []
        if found != [slug + ".png"]:
            print("警告: サムネ用 YAML がないか、filename が違います: " + slug)
            continue
        p = script("generate_thumbnail.py", str(spec), check=False, env=env, python=str(python))
        print((p.stdout + p.stderr).strip())
        if p.returncode != 0:
            print("警告: サムネの生成に失敗しました: " + slug)


def publish(dry_run: bool) -> int:
    slugs, skipped = load_slugs()
    if not slugs:
        if any(path == TOPICS for _, path in changed_files()):
            run("git", "checkout", "-q", "--", TOPICS)
        print("今日は記事を作りませんでした: " + (skipped or "理由の記載なし"))
        return 0
    if run("git", "branch", "--show-current").stdout.strip():
        raise Stop("先に prepare を実行してください（worktree がブランチ上にあります）")
    check_changes(slugs)
    dirs = ["content/posts/" + s for s in slugs]
    script("set_post_date.py", *dirs)
    if not dry_run:
        thumbnails(slugs)
    check = script("validate_post.py", "--allow-missing-image", "--json", *dirs, check=False)
    (WORK / "validate.json").write_text(check.stdout, encoding="utf-8")
    script("build_pr.py")
    title = (WORK / "pr-title.txt").read_text(encoding="utf-8")
    check_changes(slugs)
    if dry_run:
        print("--dry-run: 画像生成・push・PR 作成はしません。題名: " + title)
        return 0
    branch = "daily/%s" % datetime.now(JST).strftime("%Y-%m-%d-local-%H%M%S")
    run("git", "switch", "-q", "-c", branch)
    run("git", "add", "--", TOPICS, *dirs)
    run("git", "commit", "-q", "-m", title)
    run("git", "push", "-q", "origin", branch)
    cmd = ["gh", "pr", "create", "--base", "main", "--head", branch, "--title", title,
           "--body-file", str(WORK / "pr-body.md")]
    if (WORK / "pr-has-errors").exists():
        cmd.append("--draft")
    url = run(*cmd).stdout.strip()
    # push 済みのローカルブランチは残さない
    run("git", "switch", "-q", "--detach", "origin/main")
    run("git", "branch", "-q", "-D", branch)
    print("PR を作りました: " + url)
    return 0


def main(argv: list) -> int:
    os.environ["TZ"] = "Asia/Tokyo"
    try:
        require_worktree()
        if argv == ["prepare"]:
            return prepare()
        if argv in (["publish"], ["publish", "--dry-run"]):
            return publish("--dry-run" in argv)
        print("使い方: local_daily.py prepare | publish [--dry-run]", file=sys.stderr)
        return 1
    except (Stop, OSError, ValueError) as e:
        print("中止: %s" % e, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
