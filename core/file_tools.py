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


def hash_file(path, algorithm="sha256"):
    h = hashlib.new(algorithm)
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024*1024), b""):
            h.update(chunk)
    return h.hexdigest()


def rename_plan(paths, search, replacement, prefix="", start=1, numbered=False):
    plan = []
    for i, raw in enumerate(paths):
        p = Path(raw)
        stem = p.stem.replace(search, replacement) if search else p.stem
        name = f"{prefix}{stem}{'_' + str(start+i) if numbered else ''}{p.suffix}"
        if re.search(r'[<>:"/\\|?*\x00-\x1f]', name) or name.endswith((" ", ".")):
            raise ValueError("新文件名包含 Windows 不支持的字符")
        if name.split(".")[0].upper() in {"CON", "PRN", "AUX", "NUL", *[f"COM{i}" for i in range(1,10)], *[f"LPT{i}" for i in range(1,10)]}:
            raise ValueError("新文件名是 Windows 保留名称")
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
