"""Windows-only, local file links. The web client never provides a launch command."""
import ctypes
import os
import re
import secrets
import subprocess
import threading
import time
from pathlib import Path, PureWindowsPath

from fastapi import APIRouter, Depends, Form, HTTPException, Request
from sqlalchemy import text
from sqlalchemy.orm import Session

from .cuentas import item_de, usuario_actual
from .database import get_db
from .models import MediaType, Usuario

WINDOWS = os.name == "nt"
router = APIRouter()
GAME = MediaType.VIDEOJUEGO
VIDEO = (MediaType.PELICULA, MediaType.SERIE)
MOVIE_TYPES = (".mp4", ".mkv", ".avi", ".mov", ".m4v", ".webm", ".wmv",
               ".mpg", ".mpeg", ".ts", ".m2ts", ".flv", ".ogv", ".vob")
_picker = threading.Lock()
_lock = threading.Lock()
_pending = {}


def desktop_request(request):
    if not WINDOWS or not request.client or request.client.host not in ("127.0.0.1", "::1"):
        return False
    server = request.scope.get("server")
    if not server or request.url.scheme != "http":
        return False
    if any(h.startswith(("x-forwarded-", "tailscale-")) or h in ("forwarded", "via", "x-real-ip")
           for h in request.headers):
        return False
    return request.headers.get("host", "").lower() in {
        f"{name}:{server[1]}" for name in ("127.0.0.1", "localhost", "[::1]")}


def require_desktop(request: Request):
    if (not desktop_request(request)
            or request.headers.get("origin") != "http://" + request.headers.get("host", "")
            or request.headers.get("sec-fetch-site", "same-origin") != "same-origin"):
        raise HTTPException(403, "Open the local catalogue on the Windows PC.")


def require_action(request: Request):
    require_desktop(request)
    if request.headers.get("x-catalog-action") != "desktop":
        raise HTTPException(403, "Use the catalogue controls.")


def allowed_path(value, kind):
    if kind not in (GAME, *VIDEO) or not re.fullmatch(r'[A-Za-z]:\\[^:*?"<>|/\x00-\x1f]+', value):
        return False
    path = PureWindowsPath(value)
    return (not any(p in ("", ".", "..") or p.endswith((" ", ".")) for p in value[3:].split("\\"))
            and path.suffix.lower() in ((".exe",) if kind == GAME else MOVIE_TYPES))


def check_file(value, kind):
    if not allowed_path(value, kind):
        raise HTTPException(422, "Select a game .exe or a supported video on a local drive.")
    path = Path(value)
    try:
        resolved = path.resolve(strict=True)
        if not allowed_path(str(resolved), kind) or not resolved.is_file():
            raise OSError
        # Reject network mappings and redirected paths, including directory junctions.
        for candidate in (path, resolved):
            if ctypes.windll.kernel32.GetDriveTypeW(ctypes.c_wchar_p(candidate.anchor)) not in (2, 3, 5, 6):
                raise OSError
        if resolved != path:
            raise OSError
    except (OSError, RuntimeError):
        raise HTTPException(422, "File unavailable. Check the drive or use Edit to choose the file again.")
    return path


def windows_dialog(kind):
    """Native picker; independent of whether this Python distribution bundles Tk."""
    from ctypes import wintypes as w
    ptr = ctypes.c_void_p

    class OpenFileName(ctypes.Structure):
        _fields_ = [
            ("size", w.DWORD), ("owner", ptr), ("instance", ptr),
            ("filter", w.LPCWSTR), ("custom", ptr), ("maxCustom", w.DWORD),
            ("index", w.DWORD), ("file", ptr), ("maxFile", w.DWORD),
            ("fileTitle", ptr), ("maxTitle", w.DWORD), ("initial", ptr),
            ("caption", w.LPCWSTR), ("flags", w.DWORD), ("offset", w.WORD),
            ("extension", w.WORD), ("defaultExt", ptr), ("customData", ptr),
            ("hook", ptr), ("template", ptr), ("reserved", ptr),
            ("reservedDW", w.DWORD), ("flagsEx", w.DWORD)
        ]

    dialog = ctypes.WinDLL("comdlg32")
    show = dialog.GetOpenFileNameW
    show.argtypes = [ctypes.POINTER(OpenFileName)]
    show.restype = w.BOOL
    buffer = ctypes.create_unicode_buffer(32768)
    args = OpenFileName()
    args.size = ctypes.sizeof(args)
    args.index = 1
    args.file = ctypes.addressof(buffer)
    args.maxFile = len(buffer)
    args.caption = "Media Catalog — Choose a trusted game executable" if kind == GAME else "Media Catalog — Choose video"
    patterns = "*.exe" if kind == GAME else ";".join("*" + ext for ext in MOVIE_TYPES)
    args.filter = ("Games (*.exe)" if kind == GAME else "Video files") + "\0" + patterns + "\0\0"
    # Explorer, existing file/path, no recent list, no cwd change, hide read-only.
    args.flags = 0x80000 | 0x1000 | 0x800 | 0x2000000 | 0x8 | 0x4
    if show(ctypes.byref(args)):
        return buffer.value
    if dialog.CommDlgExtendedError():
        raise HTTPException(503, "Windows could not open the file picker.")
    return None


@router.post("/local-player/choose", dependencies=[Depends(require_action)])
def choose(kind: MediaType = Form(...), usuario: Usuario = Depends(usuario_actual)):
    if kind not in (GAME, *VIDEO):
        raise HTTPException(422, "Select a game, movie or TV series.")
    if not _picker.acquire(blocking=False):
        raise HTTPException(409, "A file picker is already open. Switch to it with Alt + Tab.")
    try:
        value = windows_dialog(kind)
    finally:
        _picker.release()
    if not value:
        return {"cancelled": True}
    path = str(check_file(value, kind))
    # A short-lived receipt lets the two save forms use only a native selection.
    token = secrets.token_urlsafe(32)
    now = time.monotonic()
    with _lock:
        for key in list(_pending):
            if _pending[key][0] < now:
                del _pending[key]
        _pending[token] = (now + 3600, usuario.id, kind, path)
    return {"token": token, "path": path}


def linked_file(db, item, request):
    if item.media_type not in (GAME, *VIDEO) or not desktop_request(request):
        return None
    if not db.scalar(text("SELECT 1 FROM sqlite_master WHERE type='table' AND name='local_player_files'")):
        return None
    return db.execute(text("SELECT path, revision FROM local_player_files WHERE item_id=:id"),
                      {"id": item.id}).mappings().first()


def save_link(request, db, item, token, remove=False):
    if not token and not remove:
        return
    require_desktop(request)
    if remove and not token:
        if linked_file(db, item, request):
            db.execute(text("DELETE FROM local_player_files WHERE item_id=:id"), {"id": item.id})
        return
    with _lock:
        selection = _pending.get(token)
        if (not selection or selection[0] < time.monotonic()
                or selection[1:3] != (item.usuario_id, item.media_type)):
            raise HTTPException(422, "Choose the file again before saving.")
        del _pending[token]
    db.flush()
    db.execute(text("""CREATE TABLE IF NOT EXISTS local_player_files (
        item_id INTEGER PRIMARY KEY REFERENCES media_items(id) ON DELETE CASCADE,
        path TEXT NOT NULL, revision TEXT NOT NULL)"""))
    db.execute(text("""INSERT OR REPLACE INTO local_player_files(item_id,path,revision)
        VALUES (:id,:path,:revision)"""),
        {"id": item.id, "path": selection[3], "revision": secrets.token_urlsafe(18)})


def launch(path, kind):
    if kind == GAME:
        subprocess.Popen([str(path)], executable=str(path), cwd=str(path.parent), shell=False)
    else:
        os.startfile(str(path), "open")


@router.post("/item/{item_id}/play", dependencies=[Depends(require_action)])
def play(item_id: int, request: Request, revision: str = Form(...), db: Session = Depends(get_db),
         usuario: Usuario = Depends(usuario_actual)):
    item = item_de(db, usuario, item_id)
    link = linked_file(db, item, request) if item else None
    if not link or link["revision"] != revision:
        raise HTTPException(404, "This link changed. Refresh the title page.")
    path = check_file(link["path"], item.media_type)
    try:
        launch(path, item.media_type)
    except OSError as exc:
        if getattr(exc, "winerror", None) == 1155:
            raise HTTPException(422, "Set a default video player for this file type in Windows.")
        raise HTTPException(422, "Windows could not open the file. Try opening it from File Explorer.")
    return {"ok": True}
