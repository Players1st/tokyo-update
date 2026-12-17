"""出典の PDF などを .work/sources/ に保存し、保存先のパスを表示する。

記事作成タスクが、チラシや募集要項の PDF を Read ツールで読むために使う。

使い方:
  python3 scripts/fetch_source.py <URL>
"""
import re
import sys
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / ".work" / "sources"
MAX_BYTES = 30 * 1024 * 1024
UA = "Mozilla/5.0 (compatible; TokyoUpdateBot/1.0)"


def main() -> int:
    if len(sys.argv) != 2:
        print("使い方: python3 scripts/fetch_source.py <URL>")
        return 2
    url = sys.argv[1]
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        print("中止: http または https の URL を指定してください")
        return 2
    name = re.sub(r"[^A-Za-z0-9._-]", "_", Path(parts.path).name) or "source"
    host = re.sub(r"[^A-Za-z0-9.-]", "_", parts.netloc)
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            data = r.read(MAX_BYTES + 1)
            ctype = r.headers.get("Content-Type", "")
    except Exception as e:  # noqa: BLE001  取得の失敗は理由だけ表示する
        print("中止: 取得できませんでした（%s）" % e.__class__.__name__)
        return 1
    if len(data) > MAX_BYTES:
        print("中止: ファイルが大きすぎます（30MB まで）")
        return 1
    if data[:5] == b"%PDF-" and not name.lower().endswith(".pdf"):
        name += ".pdf"
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / ("%s_%s" % (host, name))
    path.write_bytes(data)
    print("保存しました: %s（%d KB、%s）" % (path.relative_to(ROOT), len(data) // 1024, ctype or "種類不明"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
