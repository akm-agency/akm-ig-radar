"""Read and update specific blobs without checking out Radar's large media branches."""
import hashlib
import json
import os
import subprocess
import tempfile
from pathlib import Path


BRANCH = "pulse-cloud"
RAW = "https://raw.githubusercontent.com/akm-agency/akm-ig-radar"


def get_key():
    key = os.environ.get("AKM_SITE_KEY")
    if key:
        key = bytes.fromhex(key)
        if len(key) != 32:
            raise ValueError("Invalid AKM_SITE_KEY")
        return key
    return hashlib.pbkdf2_hmac("sha256", os.environ["AKM_SITE_PIN"].encode(),
                               b"akm-ig-radar-v1", 150_000, 32)


def crypt(data, key, nonce):
    base = key + nonce
    stream = b"".join(hashlib.sha256(base + i.to_bytes(4, "big")).digest()
                      for i in range((len(data) + 31) // 32))
    return (int.from_bytes(data, "big") ^ int.from_bytes(stream[:len(data)], "big")
            ).to_bytes(len(data), "big")


def seal(data, key):
    nonce = os.urandom(16)
    check = hashlib.sha256(key + nonce + b"ok").digest()[:16]
    return b"AKM1" + nonce + check + crypt(data, key, nonce)


def unseal(blob, key):
    nonce = blob[4:20]
    if (len(blob) < 36 or blob[:4] != b"AKM1" or
            blob[20:36] != hashlib.sha256(key + nonce + b"ok").digest()[:16]):
        raise ValueError("Invalid encrypted pult data or site key")
    return crypt(blob[36:], key, nonce)


def git(repo, *args, data=None, env=None):
    result = subprocess.run(["git", "-C", str(repo), *args], input=data, capture_output=True,
                            env={**os.environ, "GIT_TERMINAL_PROMPT": "0", **(env or {})},
                            timeout=180)
    if result.returncode:
        # A credential helper or subprocess may put credentials in an error message.
        raise RuntimeError(f"git {args[0]} failed ({result.returncode})")
    return result.stdout


class Radar:
    def __init__(self, repo, key):
        self.repo = Path(repo).resolve()
        self.key = key
        self.inbox_sha = None
        self.maps = None

    def ref(self, branch, optional=False):
        ref = f"refs/heads/{branch}"
        remote = os.environ.get("RADAR_INBOX_REMOTE", "origin") if branch == "pulse-inbox" else "origin"
        value = git(self.repo, "ls-remote", remote, ref).split()
        if not value:
            if optional:
                return None
            raise ValueError(f"Missing Radar branch {branch}")
        sha = value[0].decode()
        if subprocess.run(["git", "-C", str(self.repo), "cat-file", "-e", sha + "^{tree}"],
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode:
            # Inbox snapshots are small and may come directly from GitHub while
            # the regular origin is a relay mirror. Fetch the actual blobs here.
            sparse = [] if branch == "pulse-inbox" else ["--filter=blob:none"]
            git(self.repo, "fetch", "--no-tags", "--depth=1", *sparse, remote, sha)
        return sha

    def blob(self, sha, path):
        return git(self.repo, "show", f"{sha}:{path}")

    def files(self, sha):
        return set(git(self.repo, "ls-tree", "-r", "-z", "--name-only", sha).decode().split("\0")) if sha else set()

    def inbox(self):
        sha = self.ref("pulse-inbox")
        if sha != self.inbox_sha:
            paths = self.files(sha)
            maps = {}
            for name in ("decisions", "edits", "slotcfg"):
                path = f"pulse/inbox/{name}.enc"
                maps[name] = json.loads(unseal(self.blob(sha, path), self.key)) if path in paths else {}
            self.inbox_sha, self.maps = sha, maps
        return self.maps

    def update(self, branch, base, changes):
        if not changes:
            return base
        with tempfile.TemporaryDirectory() as directory:
            env = {"GIT_INDEX_FILE": str(Path(directory) / "index")}
            git(self.repo, "read-tree", base or "--empty", env=env)
            for path, data in changes.items():
                oid = git(self.repo, "hash-object", "-w", "--stdin", data=data).decode().strip()
                git(self.repo, "update-index", "--add", "--cacheinfo", f"100644,{oid},{path}", env=env)
            tree = git(self.repo, "write-tree", env=env).decode().strip()
            if base and tree == git(self.repo, "rev-parse", base + "^{tree}").decode().strip():
                return base
            commit = git(self.repo, "commit-tree", tree, *(["-p", base] if base else []),
                         "-m", "Обновление облачной очереди IG").decode().strip()
            ref = f"refs/heads/{branch}"
            git(self.repo, "push", "--quiet", f"--force-with-lease={ref}:{base or ''}", "origin", f"{commit}:{ref}")
            return commit


def checkpoint(root, path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    rel = path.relative_to(root).as_posix()
    git(root, "add", "--", rel)
    git(root, "commit", "--only", "-m", "Состояние издателя IG", "--", rel)
    # A lost push acknowledgement stops this invocation. Another worker reads remote state.
    git(root, "push", "--quiet", "origin", "HEAD:refs/heads/main")
