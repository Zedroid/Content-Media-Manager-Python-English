"""Manual entries and account-scoped cover art. No metadata calls on save."""
import base64
import binascii
from hashlib import sha256
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, Form, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.orm import Session

from . import local_player, numeros
from .cuentas import item_de, usuario_actual
from .database import get_db
from .flash import redirect_flash
from .models import MediaItem, MediaStatus, MediaType, Usuario
from .security import safe_external_url
from .services import generos, imports, metadata

router = APIRouter()
PREFIX = "/manual-cover/"


def checked_url(value):
    try:
        url = safe_external_url(value)
        if url and len(url) <= 500 and urlsplit(url).scheme == "https" and urlsplit(url).hostname:
            return url
    except ValueError:
        pass
    return None


def set_cover(db, item, url, encoded, remove=False):
    # Only store a browser-resized JPEG. No remote fetches or writable static folder.
    old = (item.cover_url or "").startswith(PREFIX)
    if encoded:
        try:
            data = base64.b64decode(encoded, validate=True)
        except (ValueError, binascii.Error):
            data = b""
        if not (data.startswith(b"\xff\xd8\xff") and data.endswith(b"\xff\xd9") and len(data) <= 650000):
            raise HTTPException(422, "Choose a smaller JPEG, PNG or WebP cover.")
        db.flush()
        db.execute(text("""CREATE TABLE IF NOT EXISTS manual_covers (
            item_id INTEGER PRIMARY KEY REFERENCES media_items(id) ON DELETE CASCADE,
            image BLOB NOT NULL)"""))
        db.execute(text("INSERT OR REPLACE INTO manual_covers(item_id,image) VALUES (:id,:data)"),
                   {"id": item.id, "data": data})
        item.cover_url = f"{PREFIX}{item.id}/{sha256(data).hexdigest()[:16]}"
    elif url.strip() or remove or not old:
        if old:
            db.execute(text("DELETE FROM manual_covers WHERE item_id=:id"), {"id": item.id})
        item.cover_url = safe_external_url(url) if not remove else None


@router.get("/manual-cover/{item_id}/{version}")
def cover(item_id: int, version: str, db: Session = Depends(get_db),
          usuario: Usuario = Depends(usuario_actual)):
    item = item_de(db, usuario, item_id)
    if not item or item.cover_url != f"{PREFIX}{item_id}/{version}":
        raise HTTPException(404)
    data = db.scalar(text("SELECT image FROM manual_covers WHERE item_id=:id"), {"id": item_id})
    if not data:
        raise HTTPException(404)
    return Response(data, media_type="image/jpeg", headers={"Cache-Control": "private, no-store",
                    "X-Content-Type-Options": "nosniff"})


@router.post("/manual-entry")
def create(request: Request, file_token: str = Form(""),
           media_type: MediaType = Form(...), title: str = Form(""),
           status: MediaStatus = Form(MediaStatus.PENDIENTE), year: str = Form(""),
           stars: str = Form(""), hours: str = Form(""), notes: str = Form(""),
           creator: str = Form(""), cover_url: str = Form(""), cover_data: str = Form(""),
           allow_duplicate: bool = Form(False), db: Session = Depends(get_db),
           usuario: Usuario = Depends(usuario_actual)):
    title = title.strip()
    if not 1 <= len(title) <= 255:
        raise HTTPException(422, "Enter a title of up to 255 characters.")
    if year and (not year.isascii() or not year.isdigit() or len(year) > 4 or not int(year)):
        raise HTTPException(422, "Use a year from 1 to 9999.")
    score = numeros.decimal(stars, (0, 5))
    if stars and (score is None or not (score * 2).is_integer()):
        raise HTTPException(422, "Use half-star steps from 0 to 5.")
    duration = numeros.decimal(hours, numeros.HORAS)
    if hours and duration is None:
        raise HTTPException(422, "Check the hours field.")
    if cover_url and not checked_url(cover_url):
        raise HTTPException(422, "Use an HTTPS image URL of up to 500 characters.")
    item = MediaItem(usuario_id=usuario.id, media_type=media_type, title=title,
                     status=MediaStatus.PENDIENTE, year=int(year) if year else None,
                     rating=imports._rating5_to_10(stars), creator=creator.strip() or None,
                     notes=notes.strip(), hltb_hours=duration if media_type == MediaType.VIDEOJUEGO else None)
    if not allow_duplicate:
        match = imports.Indice(db, media_type, usuario.id, con_autor=media_type == MediaType.LIBRO).buscar(
            title, item.year, item.creator)
        if match:
            return JSONResponse({"id": match.id, "title": match.title}, status_code=409)
    metadata.cambiar_estado(item, status)
    db.add(item)
    set_cover(db, item, cover_url, cover_data)
    local_player.save_link(request, db, item, file_token)
    db.flush()
    result = {"id": item.id, "title": item.title}
    db.commit()
    return result


@router.post("/item/{item_id}/fill-missing")
def fill_missing(item_id: int, media_type: MediaType = Form(...), year: str = Form(""),
                 creator: str = Form(""), overview: str = Form(""), genres: str = Form(""),
                 cover_url: str = Form(""), page_count: str = Form(""),
                 usuario: Usuario = Depends(usuario_actual), db: Session = Depends(get_db)):
    item = item_de(db, usuario, item_id)
    if not item or item.media_type != media_type:
        raise HTTPException(404)
    item.year = item.year or numeros.entero(year, numeros.AÑO)
    item.creator = item.creator or creator.strip() or None
    item.overview = item.overview or overview
    item.cover_url = item.cover_url or checked_url(cover_url)
    item.page_count = item.page_count or numeros.entero(page_count, numeros.PAGINAS)
    if not item.generos and genres:
        generos.asignar(db, item, genres)
    db.commit()
    return redirect_flash(f"/item/{item_id}", "Metadata saved.")
