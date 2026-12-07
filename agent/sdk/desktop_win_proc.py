"""Windows 进程工具（只用 ctypes，不加载 uiautomation / COM，任何线程都能调）。"""
import ctypes
import ctypes.wintypes as wt
import os

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32.OpenProcess.restype = wt.HANDLE

_name_cache: dict[int, str] = {}


def proc_name(pid: int) -> str:
    """进程 ID → 小写的可执行文件名（如 weixin.exe）；取不到返回空串。"""
    if pid in _name_cache:
        return _name_cache[pid]
    name = ""
    h = kernel32.OpenProcess(0x1000, False, pid)   # PROCESS_QUERY_LIMITED_INFORMATION
    if h:
        try:
            buf = ctypes.create_unicode_buffer(1024)
            size = wt.DWORD(len(buf))
            if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                name = os.path.basename(buf.value).lower()
        finally:
            kernel32.CloseHandle(h)
    if name:
        _name_cache[pid] = name
    return name


def running_pids(names: set[str]) -> list[int]:
    """这些进程名（小写）正在运行的进程 ID。"""
    arr = (wt.DWORD * 4096)()
    needed = wt.DWORD()
    if not kernel32.K32EnumProcesses(arr, ctypes.sizeof(arr), ctypes.byref(needed)):
        return []
    n = needed.value // ctypes.sizeof(wt.DWORD)
    return [pid for pid in arr[:n] if pid and proc_name(pid) in names]


def window_pid(hwnd) -> int:
    pid = wt.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


