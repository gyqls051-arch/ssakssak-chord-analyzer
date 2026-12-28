"""실행 파일의 창을 찾고, 누르고, 닫는다 (Win32 만 쓴다)."""

import ctypes
import ctypes.wintypes as wt
import subprocess
import time

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
user32.SetProcessDPIAware()
WM_CLOSE, WM_DROPFILES = 0x0010, 0x0233
EnumProc = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
kernel32.GlobalAlloc.restype = kernel32.GlobalLock.restype = ctypes.c_void_p
kernel32.GlobalAlloc.argtypes = [wt.UINT, ctypes.c_size_t]
kernel32.GlobalLock.argtypes = kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
user32.PostMessageW.argtypes = [wt.HWND, wt.UINT, ctypes.c_size_t, ctypes.c_ssize_t]


def windows(pid):
    """[(hwnd, 제목, 창 종류)] — 그 프로세스의 보이는 최상위 창."""
    found = []

    def each(hwnd, _):
        owner = wt.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid and user32.IsWindowVisible(hwnd):
            title, kind = ctypes.create_unicode_buffer(512), ctypes.create_unicode_buffer(256)
            user32.GetWindowTextW(hwnd, title, 512)
            user32.GetClassNameW(hwnd, kind, 256)
            found.append((hwnd, title.value, kind.value))
        return True
    user32.EnumWindows(EnumProc(each), 0)
    return found


def child_texts(hwnd):
    texts = []

    def each(child, _):
        buf = ctypes.create_unicode_buffer(2048)
        user32.GetWindowTextW(child, buf, 2048)
        if buf.value:
            texts.append(buf.value)
        return True
    user32.EnumChildWindows(hwnd, EnumProc(each), 0)
    return texts


def wait_window(pid, match, seconds):
    until = time.time() + seconds
    while time.time() < until:
        for w in windows(pid):
            if match(w):
                return w
        time.sleep(0.3)
    return None


def rect(hwnd):
    r, p = wt.RECT(), wt.POINT()
    user32.GetClientRect(hwnd, ctypes.byref(r))
    user32.ClientToScreen(hwnd, ctypes.byref(p))
    return p.x, p.y, r.right, r.bottom


def front(hwnd):
    if user32.GetForegroundWindow() != hwnd:
        user32.SetForegroundWindow(hwnd)
        time.sleep(0.4)


def press(hwnd, label):
    """창 안에서 글이 label 인 표준 단추를 누른다."""
    found = []

    def each(child, _):
        buf = ctypes.create_unicode_buffer(256)
        user32.GetWindowTextW(child, buf, 256)
        if buf.value.replace("&", "") == label:
            found.append(child)
        return True
    user32.EnumChildWindows(hwnd, EnumProc(each), 0)
    if found:
        user32.PostMessageW(found[0], 0x00F5, 0, 0)  # BM_CLICK
    return bool(found)


def click(hwnd, x, y):
    front(hwnd)
    left, top, _, _ = rect(hwnd)
    user32.SetCursorPos(left + int(x), top + int(y))
    time.sleep(0.2)
    user32.mouse_event(2, 0, 0, 0, 0)
    time.sleep(0.05)
    user32.mouse_event(4, 0, 0, 0, 0)


def key(code):
    user32.keybd_event(code, 0, 0, 0)
    user32.keybd_event(code, 0, 2, 0)


def drop(hwnd, paths):
    """탐색기에서 끌어다 놓은 것과 같은 WM_DROPFILES 를 보낸다."""
    names = ("\0".join(map(str, paths)) + "\0\0").encode("utf-16-le")
    head = (20).to_bytes(4, "little") + bytes(12) + (1).to_bytes(4, "little")
    handle = kernel32.GlobalAlloc(0x2042, len(head) + len(names))
    at = kernel32.GlobalLock(handle)
    ctypes.memmove(at, head + names, len(head) + len(names))
    kernel32.GlobalUnlock(handle)
    if not user32.PostMessageW(hwnd, WM_DROPFILES, handle, 0):
        raise ctypes.WinError(ctypes.get_last_error())


def shot(name):
    """화면을 작은 PNG 로 줄여 기록에 글로 남긴다 (파일을 올리지 않는다)."""
    import base64
    import io
    from PIL import ImageGrab
    buffer = io.BytesIO()
    ImageGrab.grab().convert("L").quantize(16).save(buffer, "PNG", optimize=True)
    print(f"SHOT {name} {base64.b64encode(buffer.getvalue()).decode()}", flush=True)


def close(process, seconds=25):
    """창을 닫고 종료 코드를 돌려준다. 안 닫히면 None."""
    main = next((w for w in windows(process.pid) if w[2] == "TkTopLevel"), None)
    if main:
        user32.PostMessageW(main[0], WM_CLOSE, 0, 0)
    try:
        return process.wait(seconds)
    except subprocess.TimeoutExpired:
        print("   닫히지 않음. 창:", windows(process.pid))
        process.kill()
        return None
