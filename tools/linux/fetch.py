"""Скачать официальные образы Debian (python:3.12-slim-bookworm) и Arch и распаковать в новые папки."""
import hashlib
import json
import sys
import tarfile
import urllib.request
from pathlib import Path

BASE = Path(sys.argv[1])
DL = BASE / "dl"
DL.mkdir(parents=True, exist_ok=True)


def get(url, headers=None):
    return urllib.request.urlopen(urllib.request.Request(url, headers=headers or {}), timeout=120)


def save(url, path, sha, headers=None):
    if not (path.exists() and hashlib.sha256(path.read_bytes()).hexdigest() == sha):
        with get(url, headers) as r, open(path, "wb") as f:
            while chunk := r.read(1 << 20):
                f.write(chunk)
    got = hashlib.sha256(path.read_bytes()).hexdigest()
    assert got == sha, (path.name, got, sha)
    print("ok", path.name, path.stat().st_size, flush=True)


def keep(member, dest):
    if member.ischr() or member.isblk() or member.isfifo():
        return None
    member = tarfile.tar_filter(member, dest)          # не даёт выйти за пределы папки
    return member.replace(mode=(member.mode or 0o644) | 0o200, deep=False)


def debian():
    root = BASE / "debian"
    if root.exists():
        return print("debian уже распакован")
    repo = "library/python"
    token = json.load(get(f"https://auth.docker.io/token?service=registry.docker.io&scope=repository:{repo}:pull"))["token"]
    auth = {"Authorization": f"Bearer {token}",
            "Accept": ", ".join(("application/vnd.oci.image.index.v1+json",
                                 "application/vnd.docker.distribution.manifest.list.v2+json",
                                 "application/vnd.oci.image.manifest.v1+json",
                                 "application/vnd.docker.distribution.manifest.v2+json"))}
    url = f"https://registry-1.docker.io/v2/{repo}/manifests/"
    index = json.load(get(url + "3.12-slim-bookworm", auth))
    digest = next(m["digest"] for m in index["manifests"]
                  if m["platform"]["architecture"] == "amd64" and m["platform"]["os"] == "linux")
    manifest = json.load(get(url + digest, auth))
    root.mkdir()
    for n, layer in enumerate(manifest["layers"]):
        path = DL / f"layer{n}.tar.gz"
        save(f"https://registry-1.docker.io/v2/{repo}/blobs/{layer['digest']}", path,
             layer["digest"].split(":")[1], {"Authorization": f"Bearer {token}"})
        with tarfile.open(path) as tar:
            for member in tar:
                if Path(member.name).name.startswith(".wh."):
                    continue
                target = root / member.name
                if target.is_symlink() or (target.exists() and not target.is_dir()):
                    target.unlink()
                tar.extract(member, root, filter=keep)
    print("debian готов")


def arch():
    root = BASE / "arch"
    if root.exists():
        return print("arch уже распакован")
    mirror = "https://geo.mirror.pkgbuild.com/iso/latest/"
    sums = get(mirror + "sha256sums.txt").read().decode()
    sha, name = next(line.split() for line in sums.splitlines() if line.endswith("archlinux-bootstrap-x86_64.tar.zst"))
    save(mirror + name, DL / name, sha)
    root.mkdir()
    with tarfile.open(DL / name, "r:zst") as tar:
        tar.extractall(root, filter=keep)
    print("arch готов")


debian()
arch()
