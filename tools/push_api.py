"""用 GitHub Git Data API 比对并推送本地 HEAD（本机 git 连 github.com 不通 / 历史分叉时用）

用法：
    python tools/push_api.py [项目路径] --status     # 只查：远端 tree vs 本地 HEAD tree + 未提交改动
    python tools/push_api.py [项目路径] --align      # 推送并复核（--align 为兼容旧调用保留）
    python tools/push_api.py [项目路径] --list status|diff

与旧版的区别（2026-12-17 重写）：
  1. 状态判断、推送后核对全部以 GitHub API 返回的**远端 tree** 为准，不再依赖本地
     origin/main 引用。本机 git fetch 时通时不通，旧版 fetch 失败时 origin/main 停在
     旧提交，BAT 就会一直误报「与线上有差异，请再运行一次」。
  2. BAT 不再尝试 git push（直连 github.com 约 40 秒后 TLS 失败），直接走 API。
  3. 推送后再 GET 一次 ref 复核 remote tree，不一致直接报错。
  4. --status 退出码：0 = 已一致且工作区干净；2 = 需要同步；1 = 出错。

其余沿用 2026-11-15 的规则：
  - 上传 git 对象字节（`git cat-file blob <sha>`），不是工作区文件；
  - 用 `git ls-tree -r HEAD` 生成完整 tree（不带 base_tree，远端多余文件自动消失）；
  - 远端已有同 sha 的 blob 直接复用；
  - HTTP 用 curl（urllib 的 POST 在这台机器上会被服务端回 500）。

注意：走网络的 git 命令统一加 -c credential.interactive=false —— 这台机器上 GCM
一旦尝试交互就挂住，加了它直接吃凭据管理器里那份 PAT。
"""
import subprocess, json, base64, sys, os, tempfile, time


def _init_console():
    """把 stdout 固定成控制台代码页，避免 python 用 UTF-8 输出、cmd 按 GBK 显示成乱码"""
    try:
        import ctypes
        cp = ctypes.windll.kernel32.GetConsoleOutputCP()
    except Exception:
        cp = 0
    enc = 'utf-8' if cp == 65001 else 'gbk'
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding=enc, errors='replace')
        except Exception:
            pass


_init_console()

FLAGS = [a for a in sys.argv[1:] if a.startswith('--')]
ARGS = [a for a in sys.argv[1:] if not a.startswith('--')]
ALIGN = '--align' in FLAGS
ROOT = ARGS[0] if ARGS else os.environ.get('GF300_ROOT', r'D:\本科文件\新资料\三百首游戏')
API = "https://api.github.com"
REPO = "tjuchq/GF300"
BRANCH = "main"
NO_PROMPT = ["-c", "credential.interactive=false"]


def git(*args, binary=False):
    r = subprocess.run(["git"] + list(args), cwd=ROOT, capture_output=True,
                       stdin=subprocess.DEVNULL)
    if r.returncode != 0:
        raise SystemExit("git %s 失败：%s" % (" ".join(args),
                                              r.stderr.decode("utf-8", "replace")[:400]))
    return r.stdout if binary else r.stdout.decode("utf-8", "replace").strip()


def cred():
    """读 GitHub 凭据。

    2026-11-28 实测：`git credential fill` 在这台机器上会挂住（GCM 走 fill 协议时
    迟迟不返回，20 秒无输出），而直接调 `git credential-manager get` 立刻返回。
    所以先试后者，再回落 fill。
    """
    for args in (["git", "credential-manager", "get"],
                 ["git"] + NO_PROMPT + ["credential", "fill"]):
        try:
            r = subprocess.run(args,
                               input="protocol=https\nhost=github.com\n\n",
                               capture_output=True, text=True, encoding="utf-8",
                               errors="replace", cwd=ROOT, timeout=25)
        except Exception:
            continue
        for line in r.stdout.splitlines():
            if line.startswith("password="):
                return line[9:]
    raise SystemExit("读不到 GitHub 凭据（凭据管理器里没有 github.com 条目？）")


_TOK = None


def token():
    global _TOK
    if _TOK is None:
        _TOK = cred()
    return _TOK


def call(method, path, body=None):
    args = ["curl", "-sS", "-X", method, API + path,
            "-H", "Authorization: Bearer " + token(),
            "-H", "Accept: application/vnd.github+json",
            "-H", "User-Agent: wb-push",
            "-H", "Content-Type: application/json",
            "--max-time", "90",
            "-w", "\n%{http_code}"]
    tmpname = None
    if body is not None:
        fd, tmpname = tempfile.mkstemp(suffix=".json")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(body, f)
        args += ["--data-binary", "@" + tmpname]
    try:
        out = subprocess.run(args, capture_output=True, text=True,
                             encoding="utf-8", errors="replace").stdout
    finally:
        if tmpname and os.path.exists(tmpname):
            os.unlink(tmpname)
    if "\n" not in out:
        raise SystemExit("curl 异常输出：" + out[:200])
    payload, code = out.rsplit("\n", 1)
    if not code.startswith("2"):
        raise SystemExit("%s %s -> HTTP %s\n%s" % (method, path, code, payload[:400]))
    return json.loads(payload) if payload.strip() else {}


def call_retry(method, path, body=None, tries=5):
    """代理偶发 502/500，重试即可（2026-11-04 实测三次里有一次失败）"""
    last = None
    for i in range(tries):
        try:
            return call(method, path, body)
        except SystemExit as e:
            last = e
            if "HTTP 5" not in str(e) and "HTTP 4" not in str(e):
                raise
            time.sleep(1.5 * (i + 1))
    raise last


def remote_state():
    """返回 (commit_sha, tree_sha, 首行提交信息)，全部取 GitHub API 的实时值。"""
    ref = call("GET", "/repos/%s/git/ref/heads/%s" % (REPO, BRANCH))
    sha = ref["object"]["sha"]
    commit = call("GET", "/repos/%s/git/commits/%s" % (REPO, sha))
    msg = (commit.get("message") or "").splitlines()
    return sha, commit["tree"]["sha"], (msg[0] if msg else "")


def remote_blobs(tree):
    """远端 tree 的全部 blob：path -> (sha, mode)"""
    out = {}
    page = call("GET", "/repos/%s/git/trees/%s?recursive=1" % (REPO, tree))
    for e in page.get("tree", []):
        if e["type"] == "blob":
            out[e["path"]] = (e["sha"], e.get("mode", "100644"))
    return out


def local_blobs():
    """本地 HEAD 的全部 blob：path -> (sha, mode)"""
    raw = git("ls-tree", "-r", "-z", "HEAD", binary=True).split(b"\0")
    out = {}
    for rec in raw:
        if not rec.strip():
            continue
        meta, path = rec.split(b"\t", 1)
        mode, typ, sha = meta.decode().split()
        if typ != "blob":                       # 子模块之类，跳过
            continue
        out[path.decode("utf-8", "replace")] = (sha, mode)
    return out


def diff_entries(old, new):
    rows = []
    for p in sorted(set(old) | set(new)):
        if p not in old:
            rows.append(("A", p))
        elif p not in new:
            rows.append(("D", p))
        elif old[p][0] != new[p][0]:
            rows.append(("M", p))
    return rows


def dirty_lines():
    out = git("-c", "core.quotepath=false", "status", "--short")
    return [l for l in out.splitlines() if l.strip()]


def show_status():
    """给 BAT 用：内容以 API 的远端 tree 为准，另列未提交改动。"""
    head = git("rev-parse", "HEAD")
    local_tree = git("rev-parse", "HEAD^{tree}")
    rsha, rtree, rmsg = remote_state()
    print("远端 %s  tree %s  「%s」" % (rsha[:8], rtree[:8], rmsg[:40]))
    print("本地 %s  tree %s" % (head[:8], local_tree[:8]))
    same = (rtree == local_tree)
    print("与线上内容：" + ("一致" if same else "有差异"))
    dirty = dirty_lines()
    print("未提交改动：" + ("无" if not dirty else "%d 个文件" % len(dirty)))
    if dirty:
        print("未提交的文件：")
        for l in dirty:
            print("  " + l)
    if not same:
        print("与线上不同的文件：")
        rows = diff_entries(remote_blobs(rtree), local_blobs())
        for st, p in rows:
            print("  %s %s" % (st, p))
        if not rows:
            print("  （无）")
    return 0 if (same and not dirty) else 2


def local_identity():
    def cfg(key):
        r = subprocess.run(["git", "config", "--get", key], cwd=ROOT, capture_output=True)
        return r.stdout.decode("utf-8", "replace").strip()
    name, email = cfg("user.name"), cfg("user.email")
    if not name or not email:
        return None
    date = git("log", "-1", "--pretty=%cI")
    return {"name": name, "email": email, "date": date} if date else None


def main():
    head = git("rev-parse", "HEAD")
    msg = git("log", "-1", "--pretty=%s") or "同步"
    local_tree = git("rev-parse", "HEAD^{tree}")

    rsha, rtree, rmsg = remote_state()
    print("远端 %s  tree %s  「%s」" % (rsha[:8], rtree[:8], rmsg[:40]))
    print("本地 %s  tree %s" % (head[:8], local_tree[:8]))

    if rtree == local_tree:
        print("内容完全一致，无需推送。")
        return 0

    # 远端现有文件（path -> sha），用于复用未改动的 blob
    seen = remote_blobs(rtree)

    raw = git("ls-tree", "-r", "-z", "HEAD", binary=True).split(b"\0")
    tree, upload, reuse = [], 0, 0
    for rec in raw:
        if not rec.strip():
            continue
        meta, path = rec.split(b"\t", 1)
        mode, typ, sha = meta.decode().split()
        path = path.decode("utf-8", "replace")
        if typ != "blob":                       # 子模块之类，跳过
            continue
        if seen.get(path, (None, None))[0] == sha:
            reuse += 1
        else:
            content = git("cat-file", "blob", sha, binary=True)
            blob = call_retry("POST", "/repos/%s/git/blobs" % REPO, {
                "content": base64.b64encode(content).decode(), "encoding": "base64"})
            sha = blob["sha"]
            upload += 1
            print("  上传 %-28s %6d B  %s" % (path, len(content), sha[:8]))
        tree.append({"path": path, "mode": mode, "type": "blob", "sha": sha})
    print("文件 %d 个：复用 %d，上传 %d" % (len(tree), reuse, upload))

    # 不带 base_tree：生成完整 tree，远端多余文件自动消失
    new_tree = call_retry("POST", "/repos/%s/git/trees" % REPO, {"tree": tree})
    print("新 tree %s（本地 %s）" % (new_tree["sha"][:8], local_tree[:8]))

    body = {"message": msg, "tree": new_tree["sha"], "parents": [rsha]}
    who = local_identity()
    if who:
        body["author"] = who
    commit = call_retry("POST", "/repos/%s/git/commits" % REPO, body)
    call_retry("PATCH", "/repos/%s/git/refs/heads/%s" % (REPO, BRANCH),
               {"sha": commit["sha"]})
    print("已推送 %s  「%s」" % (commit["sha"][:8], msg[:40]))

    # 复核：再 GET 一次 ref，确认远端 tree 就是刚建的那棵
    rsha2, rtree2, _ = remote_state()
    print("复核：远端 %s  tree %s" % (rsha2[:8], rtree2[:8]))
    if rtree2 != new_tree["sha"]:
        raise SystemExit("推送后复核失败：远端 tree %s 与新树 %s 不一致"
                         % (rtree2[:8], new_tree["sha"][:8]))
    if new_tree["sha"] != local_tree:
        print("[WARN] 远端 tree 与本地 tree 编号不同（可能含子模块/特殊权限），以远端为准。")
    print("[OK] 同步完成：远端 tree %s 与本地一致" % rtree2[:8])
    return 0


def show_list(kind):
    """给 BAT 用：打印改动清单（git 吐 UTF-8，这里按控制台编码输出）"""
    if kind == 'diff':
        rsha, rtree, _ = remote_state()
        rows = diff_entries(remote_blobs(rtree), local_blobs())
        print("\n".join("%s %s" % (st, p) for st, p in rows) if rows else "（无）")
    else:
        out = git("-c", "core.quotepath=false", "status", "--short")
        print(out if out.strip() else "（无）")


if __name__ == "__main__":
    if '--list' in sys.argv:
        i = sys.argv.index('--list')
        show_list(sys.argv[i + 1] if i + 1 < len(sys.argv) else 'status')
        sys.exit(0)
    if '--status' in FLAGS:
        sys.exit(show_status())
    sys.exit(main())
