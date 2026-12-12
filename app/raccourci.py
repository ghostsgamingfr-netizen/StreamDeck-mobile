"""
Raccourcis Windows (.lnk) « Stream Deck mobile » sur le Bureau et dans le menu Démarrer.

Créés en Python pur, directement par l'interface Windows IShellLinkW (ctypes) : pas de fichier .bat ni de
PowerShell, que les antivirus (Avast…) prennent souvent pour un virus et mettent en quarantaine.
"""
import ctypes
import os
import sys

NAME = "Stream Deck mobile.lnk"
CSIDL_PROGRAMS, CSIDL_DESKTOPDIRECTORY = 0x02, 0x10
W = ctypes.c_wchar_p


class GUID(ctypes.Structure):
    _fields_ = [("d1", ctypes.c_uint32), ("d2", ctypes.c_uint16), ("d3", ctypes.c_uint16), ("d4", ctypes.c_ubyte * 8)]


def _guid(s):
    g = GUID()
    ctypes.oledll.ole32.CLSIDFromString(W(s), ctypes.byref(g))
    return g


def _call(obj, index, *args, argtypes=(), restype=ctypes.HRESULT):
    """Appelle la méthode n° index de l'objet COM (HRESULT en échec -> OSError)."""
    vtbl = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    return ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(vtbl[index])(obj, *args)


def _folder(csidl):
    buf = ctypes.create_unicode_buffer(260)
    if ctypes.windll.shell32.SHGetFolderPathW(None, csidl, None, 0, buf) != 0:
        raise OSError("dossier Windows introuvable")
    return buf.value


def create_link(lnk_path, target, args="", workdir="", icon="", description=""):
    ole32 = ctypes.oledll.ole32
    try:
        ole32.CoInitializeEx(None, 2)  # COINIT_APARTMENTTHREADED
    except OSError:
        pass  # déjà initialisé dans ce fil
    link = ctypes.c_void_p()
    ole32.CoCreateInstance(ctypes.byref(_guid("{00021401-0000-0000-C000-000000000046}")), None, 1,  # CLSID_ShellLink
                           ctypes.byref(_guid("{000214F9-0000-0000-C000-000000000046}")), ctypes.byref(link))  # IShellLinkW
    try:
        _call(link, 20, target, argtypes=(W,))              # SetPath
        _call(link, 11, args, argtypes=(W,))                # SetArguments
        _call(link, 9, workdir, argtypes=(W,))              # SetWorkingDirectory
        _call(link, 7, description, argtypes=(W,))          # SetDescription
        if icon:
            _call(link, 17, icon, 0, argtypes=(W, ctypes.c_int))  # SetIconLocation
        pf = ctypes.c_void_p()
        _call(link, 0, ctypes.byref(_guid("{0000010B-0000-0000-C000-000000000046}")), ctypes.byref(pf),  # IPersistFile
              argtypes=(ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p)))
        try:
            _call(pf, 6, lnk_path, True, argtypes=(W, ctypes.c_int))  # Save
        finally:
            _call(pf, 2, restype=ctypes.c_ulong)  # Release
    finally:
        _call(link, 2, restype=ctypes.c_ulong)


def pythonw():
    """pythonw.exe (sans console) du Python qui fait tourner le Stream Deck."""
    exe = sys.executable
    alt = os.path.join(os.path.dirname(exe), "pythonw.exe")
    return alt if os.path.basename(exe).lower() == "python.exe" and os.path.isfile(alt) else exe


def create_shortcuts(app_dir):
    """Crée (ou remplace) les raccourcis du Bureau et du menu Démarrer. Renvoie la liste des fichiers créés."""
    root = os.path.dirname(app_dir)
    made = []
    for csidl in (CSIDL_DESKTOPDIRECTORY, CSIDL_PROGRAMS):
        path = os.path.join(_folder(csidl), NAME)
        create_link(path, pythonw(), '"%s"' % os.path.join(app_dir, "server.py"), root,
                    os.path.join(app_dir, "icone.ico"), "Lance le serveur du Stream Deck mobile (icône en bas à droite)")
        made.append(path)
    return made


def desktop_shortcut_exists():
    try:
        return os.path.isfile(os.path.join(_folder(CSIDL_DESKTOPDIRECTORY), NAME))
    except OSError:
        return False
