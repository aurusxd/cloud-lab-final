const upload = document.querySelector("#upload");
const filename = document.querySelector("[data-filename]");

upload.addEventListener("change", () => {
    const file = upload.files[0];
    filename.textContent = file ? file.name : "Выбрать файл";
    upload.setCustomValidity(file && file.size >= 10 * 1024 * 1024
        ? "Выберите файл меньше 10 МиБ."
        : "");
});

const collection = document.querySelector("[data-collection]").dataset.collection;
const pending = new Map(
    Array.from(document.querySelectorAll(".status--pending"), (badge) => [
        Number(badge.closest("[data-entry-id]").dataset.entryId), badge,
    ]),
);

async function updateStatuses() {
    try {
        const response = await fetch(window.location.pathname, {
            headers: { Accept: "application/json" },
            cache: "no-store",
        });
        if (response.ok) {
            const data = await response.json();
            for (const row of data[collection]) {
                if (!row.processed || !pending.has(row.id)) continue;
                const badge = pending.get(row.id);
                badge.textContent = "Готово";
                badge.classList.replace("status--pending", "status--ready");
                pending.delete(row.id);
            }
        }
    } finally {
        if (pending.size) window.setTimeout(checkStatuses, 4000);
    }
}

function checkStatuses() {
    updateStatuses().catch(() => {});
}

if (pending.size) window.setTimeout(checkStatuses, 2000);
