(function () {
    "use strict";
    const bar = document.getElementById("mo-bar");
    const grid = document.querySelector("[data-manual-grid]");
    if (!bar || !grid) return;
    const offset = Number(bar.dataset.offset);
    const total = Number(bar.dataset.total);
    const collection = Number(bar.dataset.collection);
    const status = document.getElementById("mo-status");
    const undo = document.getElementById("mo-undo");
    const dialog = document.getElementById("mo-dialog");
    const input = document.getElementById("mo-position");
    const moves = [];
    let version = bar.dataset.revision;
    let busy = false, current, drag, frame = 0, skipClick = false;
    const groups = new Map(Array.from(grid.querySelectorAll(".media-section"), h =>
        [h.dataset.tipo, {first:Number(h.dataset.first), last:Number(h.dataset.last),
                          title:h.querySelector("span").textContent}]));
    const nodes = () => Array.from(grid.children).filter(el => !el.classList.contains("media-section"));
    const bounds = tile => groups.get(tile.dataset.kind) || {first:1, last:total};
    const saveUrl = new URL("/manual-order", location.origin);
    if (!collection) saveUrl.search = location.search;
    if (groups.size) saveUrl.searchParams.set("orden", "tipo");
    const grip = tile => tile.querySelector(".mo-grip");
    const title = tile => tile.querySelector(".title").textContent.trim();
    const rank = tile => Number(tile.dataset.rank);
    const byId = id => document.getElementById("mo-item-" + id);
    function renumber() {
        nodes().forEach((tile, i) => {
            const pos = offset + i + 1;
            if (rank(tile) === pos) return;
            tile.dataset.rank = pos;
            const btn = grip(tile);
            btn.querySelector("span").textContent = pos;
            btn.setAttribute("aria-label", "Move " + title(tile) + ", position " + pos + " of " + total);
        });
    }
    // Wrap the entire entry, so a custom list's Remove button stays with its cover.
    nodes().forEach(entry => {
        const anchor = entry.matches("a.media-card") ? entry : entry.querySelector("a.media-card");
        const tile = document.createElement("div");
        tile.className = "mo-tile";
        tile.dataset.item = anchor.dataset.mediaId;
        tile.dataset.kind = anchor.dataset.tipo;
        tile.id = "mo-item-" + tile.dataset.item;
        anchor.draggable = false;
        const img = anchor.querySelector("img");
        if (img) img.draggable = false;
        const layer = document.createElement("div");
        layer.className = "mo-layer" + (anchor.dataset.tipo === "podcast" ? " mo-square" : "");
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "mo-grip";
        btn.title = "Drag to reorder. Click to choose a position. Arrow keys move one place.";
        btn.setAttribute("aria-haspopup", "dialog");
        btn.innerHTML = '<svg width="10" height="16" viewBox="0 0 10 16" fill="currentColor" aria-hidden="true"><circle cx="2" cy="3" r="1.4"/><circle cx="8" cy="3" r="1.4"/><circle cx="2" cy="8" r="1.4"/><circle cx="8" cy="8" r="1.4"/><circle cx="2" cy="13" r="1.4"/><circle cx="8" cy="13" r="1.4"/></svg><span></span>';
        entry.replaceWith(tile);
        layer.append(btn);
        tile.append(layer, entry);
    });
    renumber();
    const destination = location.hash.match(/^#mo-item-(\d+)$/);
    if (destination) byId(destination[1])?.scrollIntoView({block:"center"});

    function place(tile, position) {
        const other = nodes()[position - offset - 1];
        if (!other || other === tile) return;
        grid.insertBefore(tile, position > rank(tile) ? other.nextSibling : other);
        renumber();
    }

    async function move(tile, position, reason) {
        if (busy || drag || !tile || !Number.isInteger(position) ||
            position < bounds(tile).first || position > bounds(tile).last || rank(tile) === position) return;
        const old = rank(tile);
        const item = Number(tile.dataset.item);
        const onPage = position > offset && position <= offset + nodes().length;
        busy = true;
        undo.disabled = true;
        grid.setAttribute("aria-busy","true");
        status.textContent = "Saving…";
        if (onPage) place(tile, position);
        try {
            const res = await fetch(saveUrl, {
                method:"POST", credentials:"same-origin", redirect:"error",
                headers:{"Content-Type":"application/json"},
                body:JSON.stringify({item, position, collection, revision:version}),
                signal:AbortSignal.timeout(12000), keepalive:true
            });
            if (res.status === 409) throw new Error("stale");
            if (!res.ok) throw new Error("save");
            const reply = await res.json();
            if (!reply.revision || reply.position !== position) throw new Error("save");
            bar.dataset.revision = version = reply.revision;
            if (!onPage) {
                const url = new URL(location.href);
                url.searchParams.set("pagina", Math.ceil(position / Number(bar.dataset.size)));
                url.hash = tile.id;
                window.appFlash("Moved to position " + position, "success");
                location.assign(url.href);
                return;
            }
            if (reason === "undo") moves.pop();
            else {
                moves.push({tile, position:old});
                if (moves.length > 40) moves.shift();
            }
            status.textContent = "Saved · #" + position;
            if (reason !== "drag") {
                grip(tile).focus({preventScroll:true});
                tile.scrollIntoView({block:"nearest"});
            }
        } catch (error) {
            if (onPage) place(tile, old);
            const msg = error.message === "stale" ? "The order changed in another tab. Refresh before moving again." :
                "Couldn’t confirm the save. Refresh to check the order.";
            status.textContent = "Check order";
            window.appToast(msg, "error");
        } finally {
            busy = false;
            grid.removeAttribute("aria-busy");
            undo.disabled = !moves.length;
        }
    }
    undo.addEventListener("click", () => {
        const last = moves.at(-1);
        if (last) move(last.tile, last.position, "undo");
    });
    grid.addEventListener("click", e => {
        if (skipClick && e.detail !== 0) { e.preventDefault(); e.stopPropagation(); skipClick = false; return; }
        const btn = e.target.closest(".mo-grip");
        if (!btn || busy) return;
        current = btn.closest(".mo-tile");
        document.getElementById("mo-title").textContent = title(current);
        const range = bounds(current);
        input.min = range.first;
        input.max = range.last;
        if (range.title) {
            dialog.querySelector("label").textContent = range.title + " · Position " + range.first + "–" + range.last;
        }
        input.value = rank(current);
        dialog.showModal();
        input.focus();
        input.select();
    }, true);
    function jump(position) {
        dialog.close();
        move(current, position, "jump");
    }
    document.getElementById("mo-form").addEventListener("submit", e => {
        e.preventDefault();
        jump(input.valueAsNumber);
    });
    document.getElementById("mo-first").addEventListener("click", () => jump(bounds(current).first));
    document.getElementById("mo-last").addEventListener("click", () => jump(bounds(current).last));
    grid.addEventListener("keydown", e => {
        if (!e.target.closest(".mo-grip") || e.ctrlKey || e.metaKey || e.altKey) return;
        const tile = e.target.closest(".mo-tile"), n = rank(tile);
        const target = {ArrowUp:n-1, ArrowLeft:n-1, ArrowDown:n+1, ArrowRight:n+1, Home:bounds(tile).first, End:bounds(tile).last}[e.key];
        if (target === undefined) return;
        e.preventDefault();
        move(tile, target, "key");
    });
    // Pointer capture starts after a movement threshold. Plain clicks still open details.
    grid.addEventListener("dragstart", e => e.preventDefault());
    grid.addEventListener("pointerdown", e => {
        skipClick = false;
        if (busy || drag || !e.isPrimary || e.button !== 0 || e.altKey || e.ctrlKey || e.metaKey || e.shiftKey) return;
        const handle = e.target.closest(".mo-grip");
        if (!e.target.closest(".mo-tile")) return;
        if (!handle && (e.pointerType !== "mouse" || !e.target.closest("a.media-card"))) return;
        drag = {id:e.pointerId, x0:e.clientX, y0:e.clientY, tile:e.target.closest(".mo-tile")};
    });

    function targetAt(x,y) {
        const rect = grid.getBoundingClientRect();
        if (x < rect.left - 10 || x > rect.right + 10 || y < rect.top - 12 || y > rect.bottom + 12) return null;
        // The probes to either side snap the gutters between cards to a position.
        const probes = [[0,0],[-10,0],[10,0],[0,-14],[0,14],[-10,-14],[10,14],[-10,14],[10,-14]];
        for (const [dx,dy] of probes) {
            const t = document.elementFromPoint(x+dx, y+dy)?.closest(".mo-tile");
            if (t && t.parentElement === grid) return groups.size && t.dataset.kind !== drag.tile.dataset.kind ? null : t;
        }
        const last = grid.lastElementChild;
        if (groups.size && last.dataset.kind !== drag.tile.dataset.kind) return null;
        const r = last.getBoundingClientRect();
        return y >= r.top && x > r.right ? last : null;
    }
    function showTarget() {
        const d = drag;
        const t = targetAt(d.x, d.y);
        if (d.target !== t) {
            d.target?.classList.remove("mo-before","mo-after");
            d.target = t;
            if (t && t !== d.tile) t.classList.add(rank(t) < rank(d.tile) ? "mo-before" : "mo-after");
            d.indicator.textContent = t ? "#" + rank(t) : "Cancel";
        }
        const width = d.ghost.offsetWidth;
        d.ghost.style.left = Math.max(4, Math.min(d.x+14, innerWidth-width-6)) + "px";
        d.ghost.style.top = Math.max(4, Math.min(d.y+16,innerHeight-d.ghost.offsetHeight-6)) + "px";
    }
    function scrollStep() {
        if (!drag?.ghost) return;
        const edge = Math.min(80,window.innerHeight/7);
        const gap = drag.y < edge ? drag.y-edge : Math.max(0,drag.y-innerHeight+edge);
        if (gap) {
            window.scrollBy(0,Math.sign(gap)*Math.min(22,Math.ceil(Math.abs(gap)*.26)));
            showTarget();
        }
        frame = requestAnimationFrame(scrollStep);
    }
    window.addEventListener("pointermove", e => {
        if (!drag || e.pointerId !== drag.id) return;
        const d = drag;
        d.x = e.clientX;
        d.y = e.clientY;
        if (!d.ghost) {
            if (Math.hypot(d.x - d.x0, d.y - d.y0) < 6) return;
            grid.setPointerCapture(d.id);
            d.ghost = document.createElement("div");
            d.ghost.className = "mo-ghost";
            d.ghost.setAttribute("aria-hidden","true");
            d.indicator = document.createElement("b");
            const name = document.createElement("span");
            name.textContent = title(d.tile);
            d.ghost.append(d.indicator,name);
            document.body.append(d.ghost);
            d.tile.classList.add("mo-moving");
            document.documentElement.classList.add("mo-dragging");
            frame = requestAnimationFrame(scrollStep);
        }
        e.preventDefault();
        showTarget();
    }, {passive:false});
    function finish(drop, event) {
        const d = drag;
        if (!d || (event && event.pointerId !== d.id)) return;
        drag = null;
        if (!d.ghost) return;
        const target = drop ? targetAt(event.clientX, event.clientY) : null;
        cancelAnimationFrame(frame);
        skipClick = true;
        if (grid.hasPointerCapture(d.id)) grid.releasePointerCapture(d.id);
        d.ghost.remove();
        d.tile.classList.remove("mo-moving");
        d.target?.classList.remove("mo-before","mo-after");
        document.documentElement.classList.remove("mo-dragging");
        if (target) move(d.tile, rank(target), "drag");
    }
    window.addEventListener("pointerup", e => finish(true,e));
    window.addEventListener("pointercancel", e => finish(false,e));
    grid.addEventListener("lostpointercapture", e => {
        if (e.target === grid) finish(false,e);
    });
    window.addEventListener("blur", () => finish(false));
    window.addEventListener("keydown", e => {
        if (e.key === "Escape" && drag) { e.preventDefault(); finish(false); }
    }, true);
})();
