"""只读的磁盘空间扫描器（空间分析页使用）。

设计要点
--------
- 只读：从不删除、移动或修改任何文件。
- 不跟随符号链接、目录联接点（junction）或其他重解析点，避免重复统计和死循环。
- 内存有界：不保存每个文件的路径。目录树只保留到 ``max_depth`` 层、最多
  ``max_nodes`` 个节点，更深的目录把大小汇总到最近的已保留祖先（该节点标记为
  ``complete=False``，进入时可单独重新扫描并嫁接回树）；大文件用固定大小的
  最小堆只保留前 ``top_n`` 个。
- 可取消、可观察：``ScanState`` 的计数字段由扫描线程写、界面线程定时读，
  ``cancel`` 事件用于停止。
"""
from __future__ import annotations

import heapq
import os
import stat
import threading
import time
from dataclasses import dataclass, field

_REPARSE = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)


class DirNode:
    """目录节点。``size`` / ``files`` / ``dirs`` 都是递归汇总值。"""

    __slots__ = ("name", "parent", "children", "size", "files", "dirs",
                 "own_size", "own_files", "hidden_dirs", "complete", "top", "error")

    def __init__(self, name: str, parent: "DirNode | None" = None):
        self.name = name
        self.parent = parent
        self.children: list[DirNode] = []
        self.size = 0          # 递归总大小
        self.files = 0         # 递归文件数
        self.dirs = 0          # 递归子目录数
        self.own_size = 0      # 直接位于本目录的文件（含未保留的更深层目录）
        self.own_files = 0
        self.hidden_dirs = 0   # 已汇总进本节点、但未单独保留的子孙目录数
        self.complete = True   # False：子目录未完整保留，进入前需要重新扫描
        self.top: list | None = None  # 以此节点为根的扫描得到的大文件列表
        self.error = False     # 本目录无法读取

    @property
    def path(self) -> str:
        parts = []
        node = self
        while node.parent is not None:
            parts.append(node.name)
            node = node.parent
        return os.path.join(node.name, *reversed(parts)) if parts else node.name

    def ancestors(self) -> list["DirNode"]:
        """从扫描根到自身（含自身）的节点链。"""
        chain = []
        node = self
        while node is not None:
            chain.append(node)
            node = node.parent
        return chain[::-1]

    def sorted_children(self) -> list["DirNode"]:
        return sorted(self.children, key=lambda n: n.size, reverse=True)

    def find_top(self) -> list:
        """本目录内的大文件：取最近一次覆盖它的扫描结果并按路径过滤。"""
        node = self
        while node is not None and node.top is None:
            node = node.parent
        if node is None:
            return []
        if node is self:
            return list(node.top)
        prefix = os.path.normcase(self.path.rstrip("\\/") + os.sep)
        return [t for t in node.top if os.path.normcase(t[1]).startswith(prefix)]


@dataclass
class ScanState:
    """扫描进度（扫描线程写、界面线程读；只有简单赋值，靠 GIL 保证一致性）。"""

    root: str = ""
    files: int = 0
    dirs: int = 0
    bytes: int = 0
    skipped: int = 0
    links: int = 0
    current: str = ""
    started: float = field(default_factory=time.monotonic)
    finished: float = 0.0
    cancel: threading.Event = field(default_factory=threading.Event)

    @property
    def elapsed(self) -> float:
        return (self.finished or time.monotonic()) - self.started


@dataclass
class ScanResult:
    root: DirNode
    top: list            # [(size, path, mtime)]，按大小降序
    files: int
    dirs: int
    bytes: int
    skipped: int
    cancelled: bool
    elapsed: float
    links: int = 0
    top_limit: int = 300

    def release(self):
        """页面卸载或替换旧结果时主动拆除父子引用环。"""
        pending = [self.root]
        while pending:
            node = pending.pop()
            pending.extend(node.children)
            node.children.clear()
            node.parent = None
            node.top = None
        self.top.clear()


def _redirected(st) -> bool:
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & _REPARSE)


def scan(root: str, state: ScanState | None = None, *, top_n: int = 300,
         max_depth: int = 6, max_nodes: int = 80000, progress=None) -> ScanResult:
    """扫描 ``root``，返回目录树与最大的 ``top_n`` 个文件。

    取消时返回已扫描部分（``cancelled=True``）。根目录无法访问时抛出 OSError。
    """
    state = state or ScanState()
    root = os.path.abspath(root)
    state.root = root
    if _redirected(os.lstat(root)):
        raise OSError("请选择实际目录，不能扫描链接或重解析点")
    if min(top_n, max_depth) < 0 or max_nodes < 1:
        raise ValueError("扫描参数超出范围")

    tree = DirNode(root)
    heap: list[tuple[int, str, float]] = []
    nodes = 1
    cancel = state.cancel
    # 即时入栈，不保留一整层 DirEntry 及其 stat 缓存。目录枚举完成即释放句柄。
    stack: list[tuple[str, DirNode | None, DirNode, int]] = [(root, tree, tree, 0)]
    while stack and not cancel.is_set():
        path, node, bucket, depth = stack.pop()
        state.current = path
        try:
            with os.scandir(path) as entries:
                for entry in entries:
                    if cancel.is_set():
                        break
                    try:
                        st = entry.stat(follow_symlinks=False)
                    except OSError:
                        state.skipped += 1
                        continue
                    if _redirected(st):
                        state.links += 1
                        continue
                    if stat.S_ISDIR(st.st_mode):
                        state.dirs += 1
                        if node is not None and depth < max_depth and nodes < max_nodes:
                            child = DirNode(entry.name, node)
                            node.children.append(child)
                            nodes += 1
                            stack.append((entry.path, child, child, depth + 1))
                        else:
                            bucket.complete = False
                            bucket.hidden_dirs += 1
                            stack.append((entry.path, None, bucket, depth + 1))
                        continue
                    if not stat.S_ISREG(st.st_mode):
                        continue
                    size = st.st_size
                    bucket.own_size += size
                    bucket.own_files += 1
                    state.files += 1
                    state.bytes += size
                    if progress is not None and state.files % 1000 == 0:
                        progress(f"已扫描 {state.files:,} 个文件")
                    if len(heap) < top_n:
                        heapq.heappush(heap, (size, entry.path, st.st_mtime))
                    elif heap and size > heap[0][0]:
                        heapq.heapreplace(heap, (size, entry.path, st.st_mtime))
        except OSError:
            if node is tree:
                raise
            state.skipped += 1
            if node is not None:
                node.error = True
    if cancel.is_set():
        for _, node, bucket, _ in stack:
            (node or bucket).complete = False
    cancelled = cancel.is_set()
    _total(tree)
    state.finished = time.monotonic()
    tree.top = sorted(heap, reverse=True)
    return ScanResult(tree, tree.top, state.files, state.dirs, state.bytes,
                      state.skipped, cancelled, state.elapsed, state.links, top_n)


def _total(node: DirNode) -> None:
    """自底向上汇总 size / files / dirs（树深受 max_depth 限制，递归安全）。"""
    size, files, dirs = node.own_size, node.own_files, node.hidden_dirs
    for child in node.children:
        _total(child)
        size += child.size
        files += child.files
        dirs += child.dirs + 1
    node.size, node.files, node.dirs = size, files, dirs


def graft(node: DirNode, sub: ScanResult, original: ScanResult | None = None) -> None:
    """把对 ``node.path`` 的重新扫描结果嫁接到原树，并修正祖先的汇总值。"""
    if sub.cancelled or os.path.normcase(node.path) != os.path.normcase(sub.root.path):
        raise ValueError("扫描未完成或目录不匹配")
    new = sub.root
    d_size, d_files, d_dirs = new.size - node.size, new.files - node.files, new.dirs - node.dirs
    old_children = node.children
    node.children = new.children
    for child in node.children:
        child.parent = node
    node.own_size, node.own_files, node.hidden_dirs = new.own_size, new.own_files, new.hidden_dirs
    node.size, node.files, node.dirs = new.size, new.files, new.dirs
    node.complete, node.error, node.top = new.complete, new.error, new.top
    prefix = os.path.normcase(node.path.rstrip("\\/") + os.sep)
    parent = node.parent
    while parent is not None:
        if parent.top is not None:
            # 丢弃本次刷新范围内的旧路径，其他目录仍使用已有快照。
            remaining = [t for t in parent.top if not os.path.normcase(t[1]).startswith(prefix)]
            limit = original.top_limit if original else sub.top_limit
            parent.top[:] = heapq.nlargest(limit, remaining + sub.top)
        parent.size += d_size
        parent.files += d_files
        parent.dirs += d_dirs
        parent = parent.parent
    # 子树可能正在被页面导航历史引用，保留旧祖先链供页面重新定位。
    for old in old_children:
        pending = [old]
        while pending:
            detached = pending.pop()
            pending.extend(detached.children)
            detached.children.clear()
            detached.top = None
    if original is not None:
        original.files, original.dirs, original.bytes = original.root.files, original.root.dirs, original.root.size
        original.top = original.root.top or []
