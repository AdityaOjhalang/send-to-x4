"""Edge stretches a tiny page icon for the taskbar. This gives its window the sharp icon.ico instead."""
import ctypes, time
from ctypes import wintypes as w

user32 = ctypes.WinDLL("user32")
user32.SendMessageW.argtypes, user32.SendMessageW.restype = [w.HWND, w.UINT, w.WPARAM, w.LPARAM], ctypes.c_ssize_t
user32.LoadImageW.argtypes, user32.LoadImageW.restype = [w.HINSTANCE, w.LPCWSTR, w.UINT, ctypes.c_int, ctypes.c_int, w.UINT], w.HANDLE
user32.FindWindowExW.argtypes, user32.FindWindowExW.restype = [w.HWND, w.HWND, w.LPCWSTR, w.LPCWSTR], w.HWND
user32.GetDpiForWindow.argtypes = [w.HWND]
WM_GETICON, WM_SETICON, IMAGE_ICON, LR_LOADFROMFILE = 0x7F, 0x80, 1, 0x10


def keep_sharp(ico, title):
    """Runs for as long as the app does, because Edge can put its own icon back."""
    user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))  # real pixels, not scaled ones
    icons = {}
    while True:
        window = None
        while window := user32.FindWindowExW(None, window, "Chrome_WidgetWin_1", title):
            for which, base in ((0, 16), (1, 32)):  # small, big
                size = base * user32.GetDpiForWindow(window) // 96
                if size not in icons:
                    icons[size] = user32.LoadImageW(None, str(ico), IMAGE_ICON, size, size, LR_LOADFROMFILE)
                if icons[size] and user32.SendMessageW(window, WM_GETICON, which, 0) != icons[size]:
                    user32.SendMessageW(window, WM_SETICON, which, icons[size])
        time.sleep(1)
