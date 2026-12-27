"""Windows 清理器。校验和删除共用同一个文件句柄，避免路径被交换。"""
import ctypes as ct
import os
from ctypes import wintypes as wt


class _FileInfo(ct.Structure):
    _fields_ = [
        ("attributes", wt.DWORD), ("created", wt.FILETIME),
        ("accessed", wt.FILETIME), ("modified", wt.FILETIME),
        ("volume", wt.DWORD), ("size_high", wt.DWORD), ("size_low", wt.DWORD),
        ("links", wt.DWORD), ("index_high", wt.DWORD), ("index_low", wt.DWORD),
    ]


_kernel = ct.WinDLL("kernel32", use_last_error=True)


def _api(name, result, *args):
    fn = getattr(_kernel, name)
    fn.argtypes, fn.restype = args, result
    return fn


_open = _api("CreateFileW", wt.HANDLE, wt.LPCWSTR, wt.DWORD, wt.DWORD, wt.LPVOID,
             wt.DWORD, wt.DWORD, wt.HANDLE)
_info = _api("GetFileInformationByHandle", wt.BOOL, wt.HANDLE, ct.POINTER(_FileInfo))
_name = _api("GetFinalPathNameByHandleW", wt.DWORD, wt.HANDLE, wt.LPWSTR, wt.DWORD, wt.DWORD)
_set = _api("SetFileInformationByHandle", wt.BOOL, wt.HANDLE, ct.c_int, wt.LPVOID, wt.DWORD)
_close = _api("CloseHandle", wt.BOOL, wt.HANDLE)


def _ns(stamp):
    return (((stamp.dwHighDateTime << 32) | stamp.dwLowDateTime) - 116444736000000000) * 100


def delete_verified(path, size, modified, birth):
    # DELETE | FILE_READ_ATTRIBUTES，独占打开，不跟随末级重解析点。
    handle = _open(path, 0x10080, 0, None, 3, 0x00200000, None)
    if handle == wt.HANDLE(-1).value:
        raise ct.WinError(ct.get_last_error())
    try:
        info = _FileInfo()
        if not _info(handle, ct.byref(info)):
            raise ct.WinError(ct.get_last_error())
        if (info.attributes & 0x1415 or info.links != 1 or
                (info.size_high << 32 | info.size_low) != size or
                _ns(info.modified) != modified or _ns(info.created) != birth):
            return False
        # 若父目录被换成联接点，句柄返回的真实路径将不再等于原路径。
        expected = "\\\\?\\" + os.path.normpath(path)
        buf = ct.create_unicode_buffer(len(expected) * 2 + 2)
        length = _name(handle, buf, len(buf), 0)
        if not 0 < length < len(buf) or os.path.normcase(buf.value) != os.path.normcase(expected):
            return False
        flag = wt.BOOL(True)
        if not _set(handle, 4, ct.byref(flag), ct.sizeof(flag)):  # FileDispositionInfo
            raise ct.WinError(ct.get_last_error())
        return True
    finally:
        _close(handle)
