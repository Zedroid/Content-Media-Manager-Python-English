(() => {
    "use strict";
    const dialog = document.querySelector("#entry-dialog");
    if (!dialog) return;
    const form = dialog.querySelector("form"), fields = form.elements;
    const info = document.querySelector("#entry-info");
    const creatorLabels = {videojuego:"Studio",libro:"Author",pelicula:"Director",serie:"Creator",podcast:"Host"};
    function syncType() {
        const type = fields.media_type.value;
        document.querySelector("#entry-creator").textContent = creatorLabels[type];
        fields.hours.disabled = type !== "videojuego";
        fields.hours.closest("label").hidden = fields.hours.disabled;
        fields.creator.closest("label").classList.toggle("wide", fields.hours.disabled);
    }
    fields.media_type.addEventListener("change", syncType);
    syncType();

    // Re-encode locally so clipboard images and files use the same bounded format.
    for (const picker of document.querySelectorAll("[data-cover-picker]")) {
        const parent = picker.closest("form"), file = picker.querySelector("input[type=file]");
        const data = parent.elements.cover_data, url = parent.elements.cover_url;
        const preview = picker.querySelector("img"), clear = picker.querySelector("[data-clear-image]");
        const status = picker.querySelector("[role=status]");
        let generation = 0;
        function reset() {
            generation++;
            file.value = data.value = status.textContent = "";
            preview.removeAttribute("src");
            preview.hidden = clear.hidden = true;
            delete parent.dataset.preparing;
        }
        async function choose(image) {
            reset();
            if (!image) return;
            const revision = generation;
            parent.dataset.preparing = "true";
            status.textContent = "Preparing cover…";
            try {
                if (!/^image\/(jpeg|png|webp)$/.test(image.type) || image.size > 16*1024*1024)
                    throw Error("Choose a JPEG, PNG or WebP up to 16 MB.");
                const bitmap = await createImageBitmap(image);
                if (revision !== generation) { bitmap.close(); return; }
                const canvas = document.createElement("canvas");
                const scale = Math.min(1, 1200 / Math.max(bitmap.width, bitmap.height));
                canvas.width = Math.max(1, Math.round(bitmap.width*scale));
                canvas.height = Math.max(1, Math.round(bitmap.height*scale));
                canvas.getContext("2d").drawImage(bitmap,0,0,canvas.width,canvas.height);
                bitmap.close();
                let jpeg = canvas.toDataURL("image/jpeg",.88);
                if (jpeg.length > 860000) jpeg = canvas.toDataURL("image/jpeg",.66);
                if (jpeg.length > 860000 || !jpeg.startsWith("data:image/jpeg;")) throw Error("Try a smaller image.");
                data.value = jpeg.split(",")[1];
                preview.src = jpeg;
                preview.hidden = clear.hidden = false;
                url.value = "";
                if (parent.elements.remove_cover) parent.elements.remove_cover.checked = false;
                status.textContent = "Cover ready";
            } catch (err) {
                if (revision === generation) status.textContent = err.message || "Unable to read this image.";
            } finally {
                if (revision === generation) delete parent.dataset.preparing;
            }
        }
        file.addEventListener("change", () => choose(file.files[0]));
        parent.closest("dialog").addEventListener("paste", event => {
            const image = Array.from(event.clipboardData.files).find(f => f.type.startsWith("image/"));
            if (image) { event.preventDefault(); choose(image); }
        });
        clear.addEventListener("click", reset);
        url.addEventListener("input", () => {
            reset();
            if (parent.elements.remove_cover) parent.elements.remove_cover.checked = false;
        });
        parent.elements.remove_cover?.addEventListener("change", () => { reset(); url.value = ""; });
        parent.addEventListener("reset", reset);
        parent.addEventListener("submit", event => {
            if (parent.dataset.preparing) { event.preventDefault(); event.stopPropagation(); }
        });
    }
    document.addEventListener("keydown", e => {
        if (e.isComposing || e.defaultPrevented) return;
        if (dialog.open && (e.ctrlKey || e.metaKey) && e.key === "Enter") {
            e.preventDefault();
            form.requestSubmit(form.querySelector('[value=save]'));
        } else if (e.key === "m" && !e.ctrlKey && !e.metaKey && !e.altKey &&
                   !document.querySelector("dialog[open]") && !e.target.closest("input,select,textarea,[contenteditable]")) {
            e.preventDefault();
            dialog.showModal();
        }
    });
    let busy = false, saved = false;
    dialog.addEventListener("close", () => {
        if (saved) location.reload();
    });
    function showLink(prefix, result) {
        const a = document.createElement("a");
        a.href = "/item/" + result.id;
        a.textContent = result.title;
        info.replaceChildren(prefix, a);
        dialog.scrollTop = 0;
    }
    form.addEventListener("submit", async e => {
        e.preventDefault();
        if (busy || form.dataset.preparing) return;
        const again = e.submitter?.value === "again";
        const payload = new FormData(form);
        busy = true;
        form.inert = true;
        info.textContent = "Saving…";
        try {
            const send = () => fetch(form.action, {method:"POST",body:payload});
            let response = await send();
            if (response.status === 409) {
                const existing = await response.json();
                if (!confirm("Already in your library: " + existing.title + ". Save a second copy?")) {
                    showLink("Already saved: ",existing);
                    return;
                }
                payload.set("allow_duplicate","true");
                response = await send();
            }
            if (response.redirected) throw Error("Sign in again before saving.");
            const result = await response.json();
            if (!response.ok || !result.id)
                throw Error(typeof result.detail === "string" ? result.detail : "Check your entry and try again.");
            if (!again || !dialog.open) { location.assign("/item/"+result.id); return; }
            saved = true;
            form.reset();
            fields.media_type.value = payload.get("media_type");
            syncType();
            showLink("Saved: ",result);
        } catch (err) {
            info.textContent = err instanceof SyntaxError ? "Could not confirm save. Check your library." : err.message;
            dialog.scrollTop = 0;
        } finally {
            form.inert = busy = false;
            fields.namedItem("title").focus();
        }
    });
})();
