# Manual catalog and list positions. No changes to the media database schema.
import hashlib
import json
import sqlite3
from contextlib import closing
from math import ceil
from pathlib import Path

from fastapi import Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from .config import settings
from .cuentas import items_de, lista_de, usuario_actual
from .database import get_db
from .models import MediaItem, MediaStatus, MediaType, Usuario, list_items
from .services import catalogo

POSITIONS = Path(settings.db_path).with_name("manual-order.sqlite3")
PAGE_SIZE = 120

# A grouped view projects the saved order onto each type without rewriting it.
SECTION_ORDER = (MediaType.VIDEOJUEGO, MediaType.LIBRO, MediaType.PELICULA,
                 MediaType.SERIE, MediaType.PODCAST)


def grouped_positions(keys, types):
    """Map section positions to slots in the original order, including filtered views."""
    buckets = {t: [] for t in SECTION_ORDER}
    for index, key in enumerate(keys):
        if key in types:
            buckets[types[key]].append(index)
    positions, sections = [], {}
    for kind, indices in buckets.items():
        if indices:
            start = len(positions) + 1
            positions.extend(indices)
            sections[kind.value] = {"first": start, "last": len(positions), "count": len(indices)}
    return positions, sections


def identity(obj):
    # SQLite can reuse a deleted item's, account's or list's numeric ID.
    return f"{obj.id}@{obj.created_at.isoformat()}"


def scope(user, collection):
    return identity(user) + "/" + (identity(collection) if collection else "catalog")


def load_order(conn, name):
    row = conn.execute("SELECT positions FROM orders WHERE scope=?", (name,)).fetchone()
    if not row:
        return []
    keys = json.loads(row[0])
    if not isinstance(keys, list) or any(not isinstance(k, str) for k in keys):
        raise ValueError("Invalid order data")
    return keys


def revision(name, keys):
    # Reject a move from a stale tab if the displayed sequence has changed.
    return hashlib.sha256((name + "|" + "|".join(keys)).encode("ascii")).hexdigest()


def list_query(db, user, collection):
    q = items_de(db, user)
    if collection.filtro_estado:
        return q.filter(MediaItem.status == MediaStatus(collection.filtro_estado))
    return q.join(list_items, list_items.c.media_item_id == MediaItem.id).filter(
        list_items.c.list_id == collection.id
    )


def ordered(query, saved, collection, types=None):
    if saved:
        # Add new titles at the end, independently of edits to their metadata.
        query = query.order_by(MediaItem.created_at, MediaItem.id)
    elif collection is not None and not collection.filtro_estado:
        query = query.order_by(MediaItem.title, MediaItem.id)
    else:
        query = query.order_by(MediaItem.updated_at.desc(), MediaItem.id.desc())
    rows = query.with_entities(MediaItem.id, MediaItem.created_at, MediaItem.media_type)
    keys = []
    for row in rows:
        key = identity(row)
        keys.append(key)
        if types is not None:
            types[key] = row.media_type
    if saved:
        ranks = {key: index for index, key in enumerate(saved)}
        keys.sort(key=lambda key: ranks.get(key, len(saved)))
    return keys


def page_for(query, user, collection=None, page=1, show_all=False, grouped=False):
    name = scope(user, collection)
    available = True
    saved = []
    if POSITIONS.exists():
        try:
            with closing(sqlite3.connect(POSITIONS, timeout=3)) as conn:
                saved = load_order(conn, name)
        except (sqlite3.Error, ValueError, OSError):
            available = False
    types = {} if grouped else None
    keys = ordered(query, saved, collection, types)
    sections = {}
    if grouped:
        positions, sections = grouped_positions(keys, types)
        keys = [keys[i] for i in positions]
    total = len(keys)
    size = max(1, total) if collection or show_all else PAGE_SIZE
    pages = max(1, ceil(total / size))
    page = min(max(page, 1), pages)
    offset = (page - 1) * size
    selected = keys[offset:offset + size]
    if len(selected) == total:
        objects = query.all()
    else:
        objects = query.filter(MediaItem.id.in_([int(k.partition("@")[0]) for k in selected])).all()
    by_key = {identity(obj): obj for obj in objects}
    cards = [by_key[k] for k in selected if k in by_key]
    meta = {
        "sections": sections, "grouped": grouped,
        "revision": revision(name + ("/tipo" if grouped else ""), keys), "offset": offset, "total": total, "size": size,
        "collection": collection.id if collection else 0, "available": available,
        "large": not collection and total > PAGE_SIZE, "expanded": show_all,
    }
    return cards, meta, page, pages


class Move(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    item: int = Field(gt=0, le=2**63 - 1)
    position: int = Field(gt=0)
    collection: int = Field(ge=0, le=2**63 - 1)
    revision: str = Field(pattern="^[0-9a-f]{64}$")


def optional_enum(cls, value):
    try:
        return cls(value)
    except ValueError:
        return None


def save_move(move: Move, request: Request, db: Session = Depends(get_db),
              usuario: Usuario = Depends(usuario_actual)):
    collection = None
    if move.collection:
        collection = lista_de(db, usuario, move.collection)
        if not collection:
            raise HTTPException(404, "List unavailable")
    name = scope(usuario, collection)
    try:
        with closing(sqlite3.connect(POSITIONS, timeout=4)) as conn, conn:
            conn.execute("CREATE TABLE IF NOT EXISTS orders "
                         "(scope TEXT PRIMARY KEY, positions TEXT NOT NULL)")
            conn.execute("BEGIN IMMEDIATE")
            saved = load_order(conn, name)
            query = list_query(db, usuario, collection) if collection else items_de(db, usuario)
            full = ordered(query, saved, collection)
            grouped = not collection and request.query_params.get("orden") == "tipo"
            if collection:
                places = list(range(len(full)))
            else:
                p = request.query_params
                matching = catalogo.aplicar_filtros(
                    db, query, optional_enum(MediaType, p.get("tipo")),
                    optional_enum(MediaStatus, p.get("estado")), p.get("genero"),
                    p.get("tiempo"), p.get("buscar"), p.get("plataforma")
                )
                keep = {identity(r): r.media_type for r in matching.with_entities(
                    MediaItem.id, MediaItem.created_at, MediaItem.media_type)}
                if grouped:
                    places, _ = grouped_positions(full, keep)
                else:
                    places = [i for i, key in enumerate(full) if key in keep]
            visible = [full[i] for i in places]
            view = name + ("/tipo" if grouped else "")
            if move.revision != revision(view, visible):
                raise HTTPException(409, "Order changed. Refresh this page.")
            idx = next((i for i, key in enumerate(visible)
                        if key.partition("@")[0] == str(move.item)), None)
            if idx is None or move.position > len(visible):
                raise HTTPException(422, "Invalid move")
            if grouped and keep[visible[idx]] != keep[visible[move.position - 1]]:
                raise HTTPException(422, "Choose a position in this media section.")
            visible.insert(move.position - 1, visible.pop(idx))
            # In a filtered catalog only the matching positions can change.
            for i, key in zip(places, visible, strict=True):
                full[i] = key
            conn.execute("INSERT INTO orders(scope,positions) VALUES (?,?) "
                         "ON CONFLICT(scope) DO UPDATE SET positions=excluded.positions",
                         (name, json.dumps(full, separators=(",", ":"))))
        return {"revision": revision(view, visible), "position": move.position}
    except (sqlite3.Error, ValueError, OSError) as err:
        raise HTTPException(503, "Could not save order") from err
