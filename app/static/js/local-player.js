(() => {
    "use strict";
    const labels = {videojuego:"Game executable (.exe)", pelicula:"Movie file", serie:"Video file"};
    async function desktop(url, params) {
        const response = await fetch(url, {
            method:"POST", headers:{"X-Catalog-Action":"desktop"},
            body:new URLSearchParams(params), cache:"no-store"
        });
        if (response.redirected) throw Error("Sign in again and retry.");
        const data = await response.json();
        if (!response.ok) throw Error(typeof data.detail === "string" ? data.detail : "Could not open the file.");
        return data;
    }

    document.querySelectorAll("[data-local-kind]").forEach(box => {
        const form = box.closest("form");
        const type = form.elements.media_type;
        const kind = () => box.dataset.localKind || type.value;
        const field = box.querySelector("input[readonly]");
        const token = form.elements.file_token, unlink = form.elements.unlink_file;
        const browse = box.querySelector("[data-browse]"), clear = box.querySelector("[data-unlink]");
        const message = box.querySelector("[role=status]");
        let choosing = false;
        function refresh() {
            box.hidden = !labels[kind()];
            box.querySelector("[data-file-label]").textContent = labels[kind()] || "";
            field.title = field.value;
            clear.hidden = !field.value;
        }
        function resetLink() {
            token.value = "";
            field.value = field.defaultValue;
            unlink.value = "false";
            message.textContent = "";
            refresh();
        }
        if (type) type.addEventListener("change",resetLink);
        form.addEventListener("reset", () => queueMicrotask(resetLink));
        form.addEventListener("submit", e => {
            if (choosing) { e.preventDefault(); e.stopImmediatePropagation(); }
        },true);
        clear.addEventListener("click", () => {
            field.value = token.value = "";
            unlink.value = "true";
            message.textContent = field.defaultValue ? "Save to unlink. The file stays on your PC." : "";
            refresh();
        });
        browse.addEventListener("click", async () => {
            if (choosing) return;
            choosing = browse.disabled = clear.disabled = true;
            if (type) type.disabled = true;
            message.textContent = "Choose a file in Windows. Use Alt + Tab if the window is behind your browser.";
            try {
                const result = await desktop("/local-player/choose", {kind:kind()});
                message.textContent = "";
                if (!result.cancelled) {
                    token.value = result.token;
                    field.value = result.path;
                    unlink.value = "false";
                    refresh();
                }
            } catch (err) { message.textContent = err.message; }
            finally {
                choosing = browse.disabled = clear.disabled = false;
                if (type) type.disabled = false;
                browse.focus();
            }
        });
        refresh();
    });
    const play = document.querySelector("[data-play]");
    if (play) play.addEventListener("click", async () => {
        const message = document.querySelector("#play-feedback");
        play.disabled = true;
        message.textContent = "Opening…";
        try {
            await desktop(play.dataset.play,{revision:play.dataset.revision});
            message.textContent = "Sent to Windows.";
        } catch (err) { message.textContent = err.message; }
        finally { setTimeout(() => { play.disabled = false; },1000); }
    });
})();
