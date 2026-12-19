"""单实例守卫：保证同一用户名下只跑一个 Basalt 启动器。

两种模式：
  * 桌面运行（默认）：拿一个带名字的 Windows 互斥量（Named Mutex）。
    已经存在 → 用 FindWindow 找到旧实例的主窗口，把它唤到前台（必要时从
    托盘还原），然后本次进程退出 —— 双击多少次都只是「回到已有窗口」。
  * 源码 / 测试（命令行带 --multi-instance，或环境变量 BASALT_MULTI=1）：
    互斥量名字追加当前 PID 与一个随机串，天然不冲突；同时也能把「同名互斥量
    第二次 CreateMutex 会拿到 ERROR_ALREADY_EXISTS」这条逻辑单独测透。

为什么不用文件锁 / 端口占用：
  * 文件锁在进程被强杀（任务管理器）后可能留下陈旧的锁文件，下次启动会
    误判成「已经有人在跑」，比多开还糟；
  * 端口占用会和引擎/其它服务的端口冲突。
  * Windows 命名互斥量由内核在进程退出（包括强杀）时自动释放，没有残留问题。
"""
import ctypes
import ctypes.wintypes as wt
import os
import sys


def mutex_name(pid=None, salt=None):
    """互斥量名。Windows 下带 Local\\ 前缀 = 只限当前登录会话。"""
    user = os.environ.get("USERNAME") or os.environ.get("USER") or "user"
    uid = ""
    if user:
        # 用户名里的非法字符换掉，避免互斥量名非法（Windows 对象名不允许 / \\ 等）
        uid = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in user)
    base = "Local\\BasaltLauncher_%s" % (uid or "user")
    if pid is not None:
        return "%s_%s_%s" % (base, pid, salt or "x")
    return base


class InstanceGuard:
    """持有一个命名互斥量。held() 为 True 表示本进程是唯一实例。"""

    def __init__(self, name=None, pid=None, salt=None):
        self.name = name if name is not None else mutex_name()
        self._h = None
        self._err = 0
        self._last = 0

    def acquire(self):
        """尝试拿到互斥量。成功（之前没有任何人持有）返回 True。"""
        if sys.platform != "win32":
            return True                      # 非 Windows 不拦
        try:
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.CreateMutexW.restype = wt.HANDLE
            k32.CreateMutexW.argtypes = [wt.LPVOID, wt.BOOL, wt.LPCWSTR]
            h = k32.CreateMutexW(None, False, self.name)
            # 注意：ctypes.get_last_error() 读的是 WinDLL(use_last_error=True)
            # 记录的那一份；用 ctypes.windll（不记录 last error）读永远是 0，
            # 会把「已存在」误判成「新建成功」——实测过。
            self._last = ctypes.get_last_error()
            self._h = h
            self._err = self._last
            # ERROR_ALREADY_EXISTS = 183
            return bool(h) and self._last != 183
        except Exception:
            return True                      # 拿不到就放行，别把用户挡在门外

    def held(self):
        return bool(self._h) and self._err != 183

    def release(self):
        """释放（进程退出时内核也会自动释放；显式调用是为了让测试干净）。"""
        try:
            if self._h:
                ctypes.windll.kernel32.CloseHandle(self._h)
        except Exception:
            pass
        self._h = None


def find_running(title_substr):
    """按标题子串找正在运行的启动器主窗口，返回 hwnd（找不到返回 0）。"""
    if sys.platform != "win32":
        return 0
    try:
        u32 = ctypes.windll.user32
        found = []

        @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
        def _cb(hwnd, _l):
            if not u32.IsWindowVisible(hwnd):
                return True
            n = u32.GetWindowTextLengthW(hwnd)
            if n <= 0:
                return True
            buf = ctypes.create_unicode_buffer(n + 1)
            u32.GetWindowTextW(hwnd, buf, n + 1)
            if title_substr.lower() in buf.value.lower():
                found.append(hwnd)
                return False
            return True

        u32.EnumWindows(_cb, 0)
        return found[0] if found else 0
    except Exception:
        return 0


def activate(hwnd, title_substr):
    """把已有窗口带到最前。最小化/隐藏（托盘）时先恢复。

    IsIconic → ShowWindow(SW_RESTORE)；不可见（托盘隐藏）→ ShowWindow(SW_SHOW)。
    然后用 SetForegroundWindow。Windows 对「后台进程抢前台」有限制，
    真失败也不影响用户：任务栏里那个窗口还在。
    """
    if sys.platform != "win32" or not hwnd:
        return False
    try:
        u32 = ctypes.windll.user32
        if u32.IsIconic(hwnd):
            u32.ShowWindow(hwnd, 9)      # SW_RESTORE
        elif not u32.IsWindowVisible(hwnd):
            u32.ShowWindow(hwnd, 5)      # SW_SHOW
        u32.SetForegroundWindow(hwnd)
        u32.BringWindowToTop(hwnd)
        return True
    except Exception:
        return False


def find_tray_window(cls="BasaltTrayWnd"):
    """按类名找上一个实例可能存在的托盘隐藏宿主窗口；找不到返回 0。"""
    if sys.platform != "win32":
        return 0
    try:
        u32 = ctypes.windll.user32
        u32.FindWindowW.restype = wt.HWND
        u32.FindWindowW.argtypes = [wt.LPCWSTR, wt.LPCWSTR]
        h = u32.FindWindowW(cls, None)
        return int(h or 0)
    except Exception:
        return 0


def post_wake(hwnd, msg=0x0400 + 21):
    """给已有实例发「把窗口唤回来」的私有消息。"""
    if sys.platform != "win32" or not hwnd:
        return False
    try:
        ctypes.windll.user32.PostMessageW.argtypes = [wt.HWND, ctypes.c_uint,
                                                       wt.WPARAM, wt.LPARAM]
        return bool(ctypes.windll.user32.PostMessageW(hwnd, msg, 0, 0))
    except Exception:
        return False
