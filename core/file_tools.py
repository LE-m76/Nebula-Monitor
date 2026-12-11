"""Read-only file inspection and collision-checked batch rename."""
import hashlib
import os
import re
import uuid
from pathlib import Path


def is_directory_link(path):
    try:
        return bool(getattr(os.lstat(path),'st_file_attributes',0) & 0x400) or Path(path).is_symlink()
    except OSError:
        return True


HASH_ALGORITHMS = ("sha256", "sha1", "md5", "sha512")
_RESERVED = {"CON", "PRN", "AUX", "NUL", *[f"COM{i}" for i in range(1,10)], *[f"LPT{i}" for i in range(1,10)]}


def hash_file(path, algorithm="sha256", progress=None, cancel=None):
    """Hash a file in 1 MiB chunks. ``progress(percent)`` is called when the integer percent changes."""
    h = hashlib.new(algorithm)
    total = os.path.getsize(path) if progress else 0
    done, last = 0, -1
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024*1024), b""):
            if cancel is not None and cancel.is_set():
                raise InterruptedError("已取消")
            h.update(chunk)
            if progress and total:
                done += len(chunk)
                pct = done * 100 // total
                if pct != last:
                    last = pct
                    progress(pct)
    return h.hexdigest()


def new_name(path, search="", replacement="", prefix="", start=1, numbered=False, index=0,
             suffix="", digits=0):
    p = Path(path)
    stem = p.stem.replace(search, replacement) if search else p.stem
    number = f"_{start+index:0{max(0, int(digits))}d}" if numbered else ""
    return f"{prefix}{stem}{suffix}{number}{p.suffix}"


def name_problem(name):
    """Return a Chinese reason when ``name`` is not a valid Windows file name, else ''."""
    if not name.strip() or name in (".", ".."):
        return "文件名为空"
    if re.search(r'[<>:"/\\|?*\x00-\x1f]', name) or name.endswith((" ", ".")):
        return "包含 Windows 不支持的字符"
    if name.split(".")[0].upper() in _RESERVED:
        return "是 Windows 保留名称"
    return ""


def rename_preview(paths, search="", replacement="", prefix="", start=1, numbered=False,
                   suffix="", digits=0):
    """Per-row preview: dicts with source, target, status (same/ok/invalid/duplicate/exists), reason."""
    rows = []
    for i, raw in enumerate(paths):
        p = Path(raw)
        name = new_name(raw, search, replacement, prefix, start, numbered, i, suffix, digits)
        rows.append(dict(source=str(p), target=str(p.with_name(name)), name=name,
                         status="same" if name == p.name else "ok", reason=""))
    sources = {os.path.normcase(os.path.abspath(r["source"])) for r in rows}
    counts = {}
    for r in rows:
        key = os.path.normcase(os.path.abspath(r["target"]))
        counts[key] = counts.get(key, 0) + 1
    for r in rows:
        problem = name_problem(r["name"])
        key = os.path.normcase(os.path.abspath(r["target"]))
        if problem:
            r.update(status="invalid", reason=f"新文件名{problem}")
        elif counts[key] > 1:
            r.update(status="duplicate", reason="与列表中其他文件的新名称重复")
        elif r["status"] == "ok" and os.path.lexists(r["target"]) and key not in sources:
            r.update(status="exists", reason="目标位置已存在同名文件")
    return rows


def rename_plan(paths, search, replacement, prefix="", start=1, numbered=False, suffix="", digits=0):
    plan = []
    for i, raw in enumerate(paths):
        p = Path(raw)
        name = new_name(raw, search, replacement, prefix, start, numbered, i, suffix, digits)
        problem = name_problem(name)
        if problem == "是 Windows 保留名称":
            raise ValueError("新文件名是 Windows 保留名称")
        if problem:
            raise ValueError("新文件名包含 Windows 不支持的字符")
        plan.append((str(p), str(p.with_name(name))))
    sources = {os.path.normcase(os.path.abspath(a)) for a,b in plan}
    targets = [os.path.normcase(os.path.abspath(b)) for a,b in plan]
    if len(set(targets)) != len(targets):
        raise ValueError("多个文件将得到相同名称，请修改规则")
    for a,b in plan:
        if os.path.lexists(b) and os.path.normcase(os.path.abspath(b)) not in sources:
            raise FileExistsError(f"目标已存在：{b}")
    return plan


def apply_rename(plan):
    # Stage all sources first, supporting swaps and case-only renames without overwriting.
    staged, moved = [], []
    try:
        for source, target in plan:
            if source == target:
                continue
            temp = str(Path(source).with_name(".nebula-"+uuid.uuid4().hex))
            os.rename(source, temp)
            staged.append((source, temp, target))
        for source, temp, target in staged:
            if os.path.lexists(target):
                raise FileExistsError(target)
            os.rename(temp, target)
            moved.append((source, temp, target))
    except Exception as original:
        failures = []
        for source, temp, target in reversed(moved):
            try:
                os.rename(target, temp)
            except OSError as exc:
                failures.append(str(exc))
        for source, temp, target in reversed(staged):
            try:
                if os.path.lexists(temp) and not os.path.lexists(source):
                    os.rename(temp, source)
            except OSError as exc:
                failures.append(str(exc))
        if failures:
            raise RuntimeError(f"重命名失败：{original}；部分文件恢复失败：{'；'.join(failures)}") from original
        raise
    return len(staged)


def scan_space(root, progress=None, cancel=None):
    folders, largest, skipped, count = {}, [], 0, 0
    base = Path(root).resolve()
    for folder, dirs, files in os.walk(base, followlinks=False, onerror=lambda e: None):
        if cancel and cancel.is_set():
            break
        dirs[:] = [d for d in dirs if not is_directory_link(Path(folder,d))]
        for name in files:
            p = Path(folder, name)
            try:
                if p.is_symlink():
                    continue
                size = p.stat().st_size
                rel = p.relative_to(base)
                group = rel.parts[0] if len(rel.parts)>1 else "（当前目录文件）"
                folders[group] = folders.get(group, 0)+size
                largest.append((size, str(p)))
                if len(largest)>1000:
                    largest = sorted(largest, reverse=True)[:100]
                count += 1
                if progress and count % 1000 == 0:
                    progress(f"已扫描 {count:,} 个文件")
            except OSError:
                skipped += 1
    return dict(folders=sorted(folders.items(), key=lambda r:r[1], reverse=True),
                files=sorted(largest, reverse=True)[:100], count=count, skipped=skipped,
                cancelled=bool(cancel and cancel.is_set()))


def directory_listing(root, recursive=True, limit=100000):
    lines, base = [], Path(root)
    for folder, dirs, files in os.walk(base, followlinks=False):
        dirs[:] = sorted(d for d in dirs if not is_directory_link(Path(folder,d)))
        depth = len(Path(folder).relative_to(base).parts)
        lines.append("  "*depth + Path(folder).name + "/")
        lines.extend("  "*(depth+1)+f for f in sorted(files))
        if len(lines)>limit:
            lines.append("…达到清单上限，已截断")
            break
        if not recursive:
            lines.extend("  "+d+"/" for d in dirs)
            break
    return "\n".join(lines)


def directory_tree(root, recursive=True, limit=100000, cancel=None):
    """Structured listing for previews: nested dict nodes {name, dir, size, children}.

    Returns dict(tree, dirs, files, size, truncated, skipped). Symlinked folders are not followed.
    """
    base = Path(root)
    stats = dict(dirs=0, files=0, size=0, truncated=False, skipped=0, count=0)

    def walk(folder, depth):
        node = dict(name=folder.name or str(folder), dir=True, size=0, children=[])
        try:
            entries = sorted(os.scandir(folder), key=lambda e: (not e.is_dir(follow_symlinks=False), e.name.casefold()))
        except OSError:
            stats["skipped"] += 1
            return node
        for entry in entries:
            if cancel is not None and cancel.is_set():
                raise InterruptedError("已取消")
            if stats["count"] >= limit:
                stats["truncated"] = True
                break
            stats["count"] += 1
            try:
                if entry.is_dir(follow_symlinks=False):
                    stats["dirs"] += 1
                    if is_directory_link(entry.path):
                        node["children"].append(dict(name=entry.name, dir=True, size=0, children=[], link=True))
                    elif recursive:
                        child = walk(Path(entry.path), depth + 1)
                        node["children"].append(child)
                        node["size"] += child["size"]
                    else:
                        node["children"].append(dict(name=entry.name, dir=True, size=0, children=[], collapsed=True))
                else:
                    size = entry.stat(follow_symlinks=False).st_size
                    stats["files"] += 1
                    stats["size"] += size
                    node["size"] += size
                    node["children"].append(dict(name=entry.name, dir=False, size=size))
            except OSError:
                stats["skipped"] += 1
        return node

    tree = walk(base, 0)
    stats.pop("count")
    return dict(tree=tree, **stats)


def _fmt_size(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit in ("B", "KB") else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


def tree_text(tree, style="lines", sizes=False):
    """Render a directory_tree() node as text. style: 'lines' (├──) or 'indent'."""
    out = [tree["name"].rstrip("/\\") + "/"]

    def label(node):
        name = node["name"] + ("/" if node["dir"] else "")
        if sizes and not node["dir"]:
            name += f"  ({_fmt_size(node['size'])})"
        return name

    def walk(node, prefix, depth):
        kids = node.get("children", [])
        for i, child in enumerate(kids):
            last = i == len(kids) - 1
            if style == "lines":
                out.append(prefix + ("└── " if last else "├── ") + label(child))
                nxt = prefix + ("    " if last else "│   ")
            else:
                out.append("  " * (depth + 1) + label(child))
                nxt = prefix
            if child["dir"]:
                walk(child, nxt, depth + 1)

    walk(tree, "", 0)
    return "\n".join(out)
