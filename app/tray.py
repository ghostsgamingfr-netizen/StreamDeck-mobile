"""
Icône dans la zone de notification de Windows (en bas à droite), avec un menu au clic droit.
Bibliothèque standard uniquement (ctypes + API Win32). Sous Linux/macOS ce module n'est pas utilisé.

    tray = Tray(icone, "Stream Deck mobile", menu, on_click)
    tray.run()          # boucle de messages (bloquante) ; tray.stop() depuis n'importe quel fil pour quitter

`menu()` renvoie une liste d'éléments : None (séparateur) ou dict(label, action, checked=False, default=False).
"""
import ctypes
import ctypes.wintypes as w
import threading

user32 = ctypes.WinDLL("user32", use_last_error=True)
shell32 = ctypes.WinDLL("shell32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, w.HWND, w.UINT, w.WPARAM, w.LPARAM)

WM_DESTROY, WM_CLOSE, WM_NULL = 0x0002, 0x0010, 0x0000
WM_LBUTTONUP, WM_RBUTTONUP, WM_APP = 0x0202, 0x0205, 0x8000
WM_TRAY = WM_APP + 1
NIM_ADD, NIM_MODIFY, NIM_DELETE = 0, 1, 2
NIF_MESSAGE, NIF_ICON, NIF_TIP, NIF_INFO = 0x01, 0x02, 0x04, 0x10
NIIF_USER, NIIF_LARGE_ICON = 0x04, 0x20
MF_STRING, MF_SEPARATOR, MF_CHECKED = 0x0000, 0x0800, 0x0008
TPM_RIGHTBUTTON, TPM_RETURNCMD, TPM_BOTTOMALIGN = 0x0002, 0x0100, 0x0020
IMAGE_ICON, LR_LOADFROMFILE = 1, 0x0010
SM_CXSMICON = 49


class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [("cbSize", w.UINT), ("style", w.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int), ("hInstance", w.HINSTANCE), ("hIcon", w.HICON), ("hCursor", w.HANDLE),
                ("hbrBackground", w.HBRUSH), ("lpszMenuName", w.LPCWSTR), ("lpszClassName", w.LPCWSTR), ("hIconSm", w.HICON)]


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [("cbSize", w.DWORD), ("hWnd", w.HWND), ("uID", w.UINT), ("uFlags", w.UINT), ("uCallbackMessage", w.UINT),
                ("hIcon", w.HICON), ("szTip", w.WCHAR * 128), ("dwState", w.DWORD), ("dwStateMask", w.DWORD),
                ("szInfo", w.WCHAR * 256), ("uVersion", w.UINT), ("szInfoTitle", w.WCHAR * 64), ("dwInfoFlags", w.DWORD),
                ("guidItem", ctypes.c_byte * 16), ("hBalloonIcon", w.HICON)]


def _sig(f, res, *args):
    f.restype, f.argtypes = res, list(args)


_sig(user32.DefWindowProcW, LRESULT, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
_sig(user32.RegisterClassExW, w.ATOM, ctypes.POINTER(WNDCLASSEXW))
_sig(user32.CreateWindowExW, w.HWND, w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD, ctypes.c_int, ctypes.c_int, ctypes.c_int,
     ctypes.c_int, w.HWND, w.HMENU, w.HINSTANCE, w.LPVOID)
_sig(user32.DestroyWindow, w.BOOL, w.HWND)
_sig(user32.PostMessageW, w.BOOL, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
_sig(user32.GetMessageW, w.BOOL, ctypes.POINTER(w.MSG), w.HWND, w.UINT, w.UINT)
_sig(user32.TranslateMessage, w.BOOL, ctypes.POINTER(w.MSG))
_sig(user32.DispatchMessageW, LRESULT, ctypes.POINTER(w.MSG))
_sig(user32.PostQuitMessage, None, ctypes.c_int)
_sig(user32.LoadImageW, w.HANDLE, w.HINSTANCE, w.LPCWSTR, w.UINT, ctypes.c_int, ctypes.c_int, w.UINT)
_sig(user32.GetSystemMetrics, ctypes.c_int, ctypes.c_int)
_sig(user32.CreatePopupMenu, w.HMENU)
_sig(user32.AppendMenuW, w.BOOL, w.HMENU, w.UINT, ctypes.c_size_t, w.LPCWSTR)
_sig(user32.SetMenuDefaultItem, w.BOOL, w.HMENU, w.UINT, w.UINT)
_sig(user32.TrackPopupMenu, ctypes.c_int, w.HMENU, w.UINT, ctypes.c_int, ctypes.c_int, ctypes.c_int, w.HWND, w.LPVOID)
_sig(user32.DestroyMenu, w.BOOL, w.HMENU)
_sig(user32.GetCursorPos, w.BOOL, ctypes.POINTER(w.POINT))
_sig(user32.SetForegroundWindow, w.BOOL, w.HWND)
_sig(user32.RegisterWindowMessageW, w.UINT, w.LPCWSTR)
_sig(user32.MessageBoxW, ctypes.c_int, w.HWND, w.LPCWSTR, w.LPCWSTR, w.UINT)
_sig(shell32.Shell_NotifyIconW, w.BOOL, w.DWORD, ctypes.POINTER(NOTIFYICONDATAW))
_sig(kernel32.GetModuleHandleW, w.HMODULE, w.LPCWSTR)


def message_box(text, title="Stream Deck mobile", error=False):
    user32.MessageBoxW(None, text, title, 0x10 if error else 0x40)


def _dark_menus():
    """Menus sombres si Windows est en mode sombre (fonctions non documentées de uxtheme, Windows 10 1903+)."""
    try:
        ux = ctypes.WinDLL("uxtheme")
        set_mode = ux[135]  # SetPreferredAppMode
        set_mode.argtypes, set_mode.restype = [ctypes.c_int], ctypes.c_int
        set_mode(1)         # AllowDark : suit le thème de Windows
        ux[136]()           # FlushMenuThemes
    except (OSError, AttributeError):
        pass


class Tray:
    def __init__(self, icon_path, tooltip, menu, on_click=None):
        self.icon_path, self.tooltip, self.menu, self.on_click = icon_path, tooltip[:127], menu, on_click
        self.hwnd = None
        self._taskbar_created = -1
        self.ready = threading.Event()
        self._proc = WNDPROC(self._wndproc)  # gardé en mémoire tant que la fenêtre existe

    def _load_icon(self, size):
        return user32.LoadImageW(None, self.icon_path, IMAGE_ICON, size, size, LR_LOADFROMFILE)

    def _nid(self, flags):
        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd, nid.uID, nid.uFlags = self.hwnd, 1, flags
        return nid

    def _add(self):
        nid = self._nid(NIF_MESSAGE | NIF_ICON | NIF_TIP)
        nid.uCallbackMessage, nid.hIcon, nid.szTip = WM_TRAY, self.icon, self.tooltip
        if not shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid)):
            print("  icône : impossible de l'ajouter en bas à droite (erreur Windows %d)" % ctypes.get_last_error())
        else:
            print("  Icône ajoutée en bas à droite (clic droit pour les options).")

    def notify(self, title, text):
        """Petite notification Windows à côté de l'icône."""
        if not self.hwnd:
            return
        nid = self._nid(NIF_INFO)
        nid.szInfoTitle, nid.szInfo = title[:63], text[:255]
        nid.dwInfoFlags = NIIF_USER | NIIF_LARGE_ICON
        nid.hBalloonIcon = self.big_icon
        shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid))

    def _show_menu(self):
        items = [it for it in self.menu()]
        hmenu = user32.CreatePopupMenu()
        actions = {}
        for n, it in enumerate(items, start=1):
            if it is None:
                user32.AppendMenuW(hmenu, MF_SEPARATOR, 0, None)
                continue
            user32.AppendMenuW(hmenu, MF_STRING | (MF_CHECKED if it.get("checked") else 0), n, it["label"])
            actions[n] = it["action"]
            if it.get("default"):
                user32.SetMenuDefaultItem(hmenu, n, 0)
        pt = w.POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        user32.SetForegroundWindow(self.hwnd)  # sinon le menu ne se ferme pas en cliquant ailleurs
        cmd = user32.TrackPopupMenu(hmenu, TPM_RIGHTBUTTON | TPM_RETURNCMD | TPM_BOTTOMALIGN, pt.x, pt.y, 0, self.hwnd, None)
        user32.PostMessageW(self.hwnd, WM_NULL, 0, 0)
        user32.DestroyMenu(hmenu)
        if cmd in actions:
            threading.Thread(target=actions[cmd], daemon=True).start()

    def _wndproc(self, hwnd, msg, wparam, lparam):
        try:
            if msg == WM_TRAY:
                if lparam == WM_RBUTTONUP:
                    self._show_menu()
                elif lparam == WM_LBUTTONUP and self.on_click:
                    threading.Thread(target=self.on_click, daemon=True).start()
                return 0
            if msg == self._taskbar_created:  # l'explorateur Windows a redémarré : on remet l'icône
                self._add()
                return 0
            if msg == WM_CLOSE:
                user32.DestroyWindow(hwnd)
                return 0
            if msg == WM_DESTROY:
                shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(self._nid(0)))
                user32.PostQuitMessage(0)
                return 0
        except Exception as e:  # une erreur ici ne doit jamais faire planter Windows/Python
            print("icône : erreur", e)
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def run(self):
        try:
            user32.SetProcessDPIAware()  # icône et menu nets sur les écrans à 125 % / 150 %
        except (OSError, AttributeError):
            pass
        _dark_menus()
        hinst = kernel32.GetModuleHandleW(None)
        wc = WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
        wc.lpfnWndProc, wc.hInstance, wc.lpszClassName = self._proc, hinst, "StreamDeckMobileTray"
        user32.RegisterClassExW(ctypes.byref(wc))
        self._taskbar_created = user32.RegisterWindowMessageW("TaskbarCreated")
        self.hwnd = user32.CreateWindowExW(0, wc.lpszClassName, "Stream Deck mobile", 0, 0, 0, 0, 0, None, None, hinst, None)
        small = user32.GetSystemMetrics(SM_CXSMICON) or 16
        self.icon, self.big_icon = self._load_icon(small), self._load_icon(48)
        self._add()
        self.ready.set()
        msg = w.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))

    def stop(self):
        if self.hwnd:
            user32.PostMessageW(self.hwnd, WM_CLOSE, 0, 0)
