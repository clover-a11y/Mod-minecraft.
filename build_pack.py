#!/usr/bin/env python3
"""Dựng file .mrpack từ pack.json bằng dữ liệu thật của Modrinth.

Với mỗi mod trong pack.json, script:
  1. tìm bản mới nhất cho đúng Minecraft + Fabric (thử các bản dự phòng nếu cần),
  2. tự thêm các thư viện "required" mà Modrinth khai báo,
  3. báo lỗi nếu hai mod đã chọn khai báo "incompatible" với nhau,
  4. lấy sha1/sha512/kích thước/URL từ Modrinth, tuỳ chọn tải lại để đối chiếu hash,
  5. ghi modrinth.index.json và gộp thư mục overrides.

Chỉ dùng thư viện chuẩn của Python 3.9+.
"""
import argparse
import hashlib
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

API = os.environ.get("MODRINTH_API", "https://api.modrinth.com/v2").rstrip("/")
FABRIC_META = os.environ.get("FABRIC_META", "https://meta.fabricmc.net/v2").rstrip("/")
REPO = os.environ.get("GITHUB_REPOSITORY", "local")
UA = os.environ.get("MODRINTH_UA", f"{REPO}/lite-pack-builder/1.0")
ENV_MAP = {"required": "required", "optional": "optional", "unsupported": "unsupported"}


class BuildError(Exception):
    pass


def http_json(url, retries=4):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    last = None
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                remaining = r.headers.get("X-Ratelimit-Remaining")
                data = json.load(r)
                if remaining is not None and remaining.isdigit() and int(remaining) < 5:
                    time.sleep(float(r.headers.get("X-Ratelimit-Reset", "5")))
                return data
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            last = e
            if e.code == 429:
                time.sleep(float(e.headers.get("X-Ratelimit-Reset", "10")) + 1)
            elif e.code >= 500:
                time.sleep(2 * (attempt + 1))
            else:
                raise BuildError(f"HTTP {e.code} khi gọi {url}")
        except (urllib.error.URLError, TimeoutError) as e:
            last = e
            time.sleep(2 * (attempt + 1))
    raise BuildError(f"Không gọi được {url}: {last}")


def qs(**params):
    return "&".join(f"{k}={urllib.parse.quote(json.dumps(v) if isinstance(v, list) else str(v))}"
                    for k, v in params.items())


class Resolver:
    def __init__(self, mc_versions, loader, allow_prerelease):
        self.mc_versions = mc_versions
        self.loader = loader
        self.allow_prerelease = allow_prerelease
        self.projects = {}
        self.chosen = {}      # project_id -> version
        self.reason = {}      # project_id -> "chọn trực tiếp" hoặc "thư viện của X"
        self.warnings = []
        self.optional_deps = {}

    def project(self, key):
        if key not in self.projects:
            p = http_json(f"{API}/project/{urllib.parse.quote(key)}")
            if p is None:
                raise BuildError(f"Không tìm thấy mod '{key}' trên Modrinth")
            self.projects[key] = p
            self.projects[p["id"]] = p
        return self.projects[key]

    def best_version(self, key):
        proj = self.project(key)
        for i, mcv in enumerate(self.mc_versions):
            versions = http_json(
                f"{API}/project/{proj['id']}/version?" + qs(loaders=[self.loader], game_versions=[mcv])) or []
            releases = [v for v in versions if v["version_type"] == "release"]
            pre = [v for v in versions if v["version_type"] != "release"]
            pick = releases[0] if releases else (pre[0] if pre and self.allow_prerelease else None)
            if pick is None:
                continue
            if pick["version_type"] != "release":
                self.warnings.append(f"{proj['title']}: chỉ có bản {pick['version_type']} ({pick['version_number']})")
            if i > 0:
                self.warnings.append(
                    f"{proj['title']}: không có bản cho {self.mc_versions[0]}, dùng bản cho {mcv} ({pick['version_number']})")
            return pick
        raise BuildError(f"'{proj['title']}' không có bản Fabric cho {', '.join(self.mc_versions)}")

    def add(self, key, why):
        proj = self.project(key)
        pid = proj["id"]
        if pid in self.chosen:
            return
        ver = self.best_version(pid)
        self.chosen[pid] = ver
        self.reason[pid] = why
        for dep in ver.get("dependencies", []):
            kind = dep.get("dependency_type")
            if kind == "optional" and dep.get("project_id"):
                self.optional_deps.setdefault(proj["title"], set()).add(dep["project_id"])
            if kind != "required":
                continue
            dpid = dep.get("project_id")
            if not dpid and dep.get("version_id"):
                v = http_json(f"{API}/version/{dep['version_id']}")
                dpid = v and v["project_id"]
            if not dpid:
                self.warnings.append(f"{proj['title']}: có phụ thuộc bắt buộc không xác định được, bỏ qua")
                continue
            if dpid in self.chosen:
                continue
            if dep.get("version_id"):
                pinned = http_json(f"{API}/version/{dep['version_id']}")
                if pinned and self.loader in pinned["loaders"]:
                    self.chosen[dpid] = pinned
                    self.reason[dpid] = f"thư viện của {proj['title']}"
                    self.project(dpid)
                    self._follow(pinned)
                    continue
            self.add(dpid, f"thư viện của {proj['title']}")

    def _follow(self, ver):
        for dep in ver.get("dependencies", []):
            if dep.get("dependency_type") == "required" and dep.get("project_id") not in self.chosen:
                self.add(dep["project_id"], f"thư viện của {self.project(ver['project_id'])['title']}")

    def check_incompatible(self):
        errors = []
        for pid, ver in self.chosen.items():
            for dep in ver.get("dependencies", []):
                if dep.get("dependency_type") == "incompatible" and dep.get("project_id") in self.chosen:
                    a = self.project(pid)["title"]
                    b = self.project(dep["project_id"])["title"]
                    errors.append(f"{a} không tương thích với {b}")
        if errors:
            raise BuildError("Xung đột mod:\n  - " + "\n  - ".join(sorted(set(errors))))


def pick_file(ver):
    files = ver["files"]
    primary = [f for f in files if f.get("primary")] or files
    f = primary[0]
    if not f["filename"].endswith(".jar"):
        raise BuildError(f"{ver['name']}: file chính không phải .jar ({f['filename']})")
    return f


def verify_download(f):
    h = hashlib.sha512()
    req = urllib.request.Request(f["url"], headers={"User-Agent": UA})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                size = 0
                while True:
                    chunk = r.read(1 << 16)
                    if not chunk:
                        break
                    h.update(chunk)
                    size += len(chunk)
            break
        except (urllib.error.URLError, TimeoutError):
            if attempt == 2:
                raise BuildError(f"Không tải được {f['filename']} để đối chiếu hash")
            time.sleep(2)
    if h.hexdigest() != f["hashes"]["sha512"] or size != f["size"]:
        raise BuildError(f"Hash/kích thước không khớp: {f['filename']}")


def latest_fabric_loader():
    data = http_json(f"{FABRIC_META}/versions/loader")
    stable = [x for x in data or [] if x.get("stable")]
    if not stable:
        raise BuildError("Không lấy được phiên bản Fabric Loader")
    return stable[0]["version"]


def collect_overrides(root, selected_slugs):
    """Trả về danh sách (đường dẫn trong zip, đường dẫn file)."""
    out = []
    dirs = [root / "common"] + [root / "by-mod" / s for s in selected_slugs]
    for d in dirs:
        if not d.is_dir():
            continue
        for p in sorted(d.rglob("*")):
            if p.is_file():
                out.append(("overrides/" + p.relative_to(d).as_posix(), p))
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pack", default="pack.json")
    ap.add_argument("--max-tier", type=int, default=99, help="chỉ lấy mod có tier <= số này (để dò lỗi từng bước)")
    ap.add_argument("--out", default="dist")
    ap.add_argument("--verify", action="store_true", help="tải từng file và đối chiếu sha512")
    args = ap.parse_args(argv)

    base = Path(args.pack).resolve().parent
    pack = json.loads(Path(args.pack).read_text(encoding="utf-8"))
    mc_versions = [pack["minecraft"]] + pack.get("minecraftFallbacks", [])
    mods = [m for m in pack["mods"] if m.get("tier", 1) <= args.max_tier]
    if not mods:
        raise BuildError("Không có mod nào trong tier đã chọn")

    res = Resolver(mc_versions, pack.get("loader", "fabric"), pack.get("allowPrerelease", True))
    missing = []
    for m in mods:
        try:
            res.add(m["slug"], "chọn trực tiếp")
        except BuildError as e:
            missing.append(str(e))
    if missing:
        raise BuildError("Không xử lý được:\n  - " + "\n  - ".join(missing))
    res.check_incompatible()

    loader_version = pack.get("loaderVersion", "latest")
    if loader_version == "latest":
        loader_version = latest_fabric_loader()

    files, rows, total = [], [], 0
    for pid, ver in sorted(res.chosen.items(), key=lambda kv: res.project(kv[0])["title"].lower()):
        proj = res.project(pid)
        f = pick_file(ver)
        if args.verify:
            verify_download(f)
        files.append({
            "path": "mods/" + f["filename"],
            "hashes": {"sha1": f["hashes"]["sha1"], "sha512": f["hashes"]["sha512"]},
            "env": {"client": ENV_MAP.get(proj.get("client_side"), "optional"),
                    "server": ENV_MAP.get(proj.get("server_side"), "optional")},
            "downloads": [f["url"]],
            "fileSize": f["size"],
        })
        total += f["size"]
        rows.append((proj["title"], ver["version_number"], f["size"], res.reason[pid]))
    paths = [x["path"] for x in files]
    if len(paths) != len(set(paths)):
        raise BuildError("Có hai file trùng tên trong mods/")

    suffix = "" if args.max_tier >= 99 else f"_tier{args.max_tier}"
    slug_of = {res.project(pid)["slug"] for pid in res.chosen}
    index = {
        "game": "minecraft", "formatVersion": 1,
        "versionId": pack["version"] + suffix, "name": pack["name"], "summary": pack.get("summary", ""),
        "files": files,
        "dependencies": {"minecraft": pack["minecraft"], "fabric-loader": loader_version},
    }
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    fname = f"{pack['name'].replace(' ', '_')}_{pack['minecraft']}-{pack['version']}{suffix}.mrpack"
    with zipfile.ZipFile(out / fname, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("modrinth.index.json", json.dumps(index, indent=2, ensure_ascii=False))
        for arc, src in collect_overrides(base / "overrides", slug_of):
            z.write(src, arc)

    lines = [f"# {pack['name']} {pack['version']}{suffix}", "",
             f"Minecraft {pack['minecraft']}, Fabric Loader {loader_version}", "",
             f"{len(rows)} mod, {total / 1048576:.1f} MB", "",
             "| Mod | Phiên bản | Dung lượng | Lý do |", "|---|---|---|---|"]
    lines += [f"| {t} | {v} | {s / 1048576:.2f} MB | {r} |" for t, v, s, r in rows]
    if res.warnings:
        lines += ["", "## Cảnh báo"] + [f"- {w}" for w in res.warnings]
    if res.optional_deps:
        for mod, ids in sorted(res.optional_deps.items()):
            lines.append(f"- {mod}: " + ", ".join(sorted(res.project(i)["title"] for i in ids)))
    (out / "BUILD_REPORT.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    print(f"\n=> {out / fname}")


if __name__ == "__main__":
    try:
        main()
    except BuildError as e:
        print(f"LỖI: {e}", file=sys.stderr)
        sys.exit(1)
