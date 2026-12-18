const byId = id => document.getElementById(id);
const company = byId("company"), order = byId("order"), kind = byId("kind"), workorder = byId("workorder");
const setStatus = value => { byId("status").textContent = value; };
let db, profile, session, busy = false, saving = false, installPrompt;
const lastErrors = new Map();

function openStore() {
    return new Promise((resolve, reject) => {
        const req = indexedDB.open("steps-nursery-offline", 1);
        req.onupgradeneeded = () => {
            req.result.createObjectStore("profile");
            req.result.createObjectStore("outbox", {keyPath: "id"});
        };
        req.onsuccess = () => resolve(req.result);
        req.onerror = () => reject(req.error);
    });
}
function request(store, mode, work) {
    return new Promise((resolve, reject) => {
        const tx = db.transaction(store, mode), req = work(tx.objectStore(store));
        tx.oncomplete = () => resolve(req.result);
        tx.onabort = () => reject(tx.error);
    });
}
async function getJSON(path, options = {}) {
    const response = await fetch("/nursery-offline/" + path, {cache:"no-store", ...options});
    if (!response.ok || !response.headers.get("Content-Type")?.includes("application/json")) throw new Error("Sesión no disponible");
    return response.json();
}
const ownRows = async () => profile ? (await request("outbox", "readonly", s => s.getAll()))
    .filter(item => item.uid === profile.uid && item.company === profile.company) : [];
const option = (label, value) => new Option(label, value);
const workKinds = {
    workorder_time: "Seguimiento de tiempo",
    workorder_output: "Producción",
    workorder_component: "Componentes empleados",
};
const labels = {...workKinds, germination:"Germinación", watering:"Riego", observation:"Observación"};
const selectedOrder = () => profile?.orders.find(item => item.id === Number(order.value));
const selectedWorkorder = () => selectedOrder()?.workorders?.find(item => item.id === Number(workorder.value));
const selectedComponent = () => selectedWorkorder()?.components.find(item => item.id === Number(byId("component").value));

function choices(select, rows, placeholder) {
    const previous = select.value;
    select.replaceChildren(option(placeholder, ""), ...rows.map(item => option(item.name, item.id)));
    if (rows.some(item => String(item.id) === previous)) select.value = previous;
}

function showComponent() {
    const component = selectedComponent();
    const quantity = byId("component-quantity");
    quantity.value = component ? component.quantity || component.planned || "" : "";
    quantity.readOnly = !!component?.fixed;
    byId("component-unit").textContent = component ? component.unit : "";
}

function showWorkorder() {
    const selected = selectedWorkorder();
    const available = {
        workorder_time: !!(selected && profile.employees?.length && profile.losses?.length),
        workorder_output: !!selected?.output,
        workorder_component: !!selected?.components.length,
    };
    for (const entry of kind.options) {
        if (entry.value in available) entry.hidden = entry.disabled = !available[entry.value];
    }
    if (kind.selectedIndex < 0 || kind.selectedOptions[0].disabled)
        kind.value = Object.keys(available).find(key => available[key]) || "germination";
    choices(byId("employee"), profile?.employees || [], "Seleccione trabajador");
    choices(byId("loss"), profile?.losses || [], "Seleccione productividad");
    choices(byId("tray"), profile?.trays || [], "Sin bandejas");
    choices(byId("component"), selected?.components || [], "Seleccione componente");
    byId("output-label").textContent = selected?.output ? selected.output.name + " · " + selected.output.unit : "";
    showComponent();
    toggle();
}
function showOrder() {
    const items = selectedOrder()?.workorders || [];
    choices(workorder, items.map(item => ({...item, name: item.assigned_to_me ? `${item.name} · Asignada a mí` : item.name})), "Seleccione una OT");
    workorder.disabled = !items.length;
    showWorkorder();
}

async function show() {
    const conflict = profile && session && profile.uid !== session.uid;
    const allowed = profile && (!session || session.companies.some(c => c.id === profile.company));
    const rows = conflict ? [] : await ownRows();
    const orders = !conflict && allowed ? profile.orders : [];
    const chosen = order.value;
    order.replaceChildren(option("Seleccione orden", ""), ...orders.map(item => option(item.name, item.id)));
    order.value = orders.some(item => String(item.id) === chosen) ? chosen : "";
    byId("entry").disabled = !orders.length;
    showOrder();
    byId("workspace").textContent = !profile ? "Descargue las órdenes con internet antes de salir." : conflict ?
        "Hay otra sesión. Vuelva a ingresar con el usuario que preparó el dispositivo." :
        profile.name + " · " + orders.length + " órdenes descargadas.";
    byId("queue-count").textContent = rows.length + " por sincronizar";
    byId("pending").replaceChildren(...rows.slice(0, 30).map(item => {
        const li = document.createElement("li");
        li.textContent = [item.order_name, item.workorder_name, labels[item.kind]].filter(Boolean).join(" · ")
            + (lastErrors.has(item.id) ? " · " + lastErrors.get(item.id) : "");
        return li;
    }));
    byId("prepare").disabled = busy || !session || !company.value || !!conflict;
    byId("sync").disabled = busy || !rows.length || !session || !!conflict || !allowed;
}
async function reconnect() {
    try {
        session = await getJSON("session");
        company.replaceChildren(...session.companies.map(item => option(item.name, item.id)));
        if (profile && session.companies.some(item => item.id === profile.company)) company.value = String(profile.company);
        company.disabled = !session.companies.length;
        setStatus("Conectado. Puede descargar órdenes y sincronizar capturas.");
    } catch {
        session = null;
        company.disabled = true;
        setStatus(navigator.onLine ? "Inicie sesión en Odoo para actualizar o sincronizar." : "Sin conexión. Las capturas se guardan en este dispositivo.");
    }
    byId("login").hidden = !!session || !navigator.onLine;
    await show();
}
async function sync() {
    if (busy || !profile || !session || session.uid !== profile.uid) return;
    busy = true;
    await show();
    try {
        const rows = (await ownRows()).slice(0, 30);
        if (!rows.length) return;
        const body = new FormData();
        body.set("csrf_token", session.csrf); body.set("uid", String(profile.uid));
        body.set("company", String(profile.company));
        body.set("batch", JSON.stringify(rows.map(({id, order_id, performed_at, kind, sample, germinated, note,
            workorder_id, detail}) => ({id, order_id, performed_at, kind, sample, germinated, note, workorder_id, detail}))));
        const results = await getJSON("sync", {method:"POST", body});
        const submitted = new Set(rows.map(row => row.id));
        let sent = 0;
        for (const item of results) {
            if (!submitted.has(item.id)) continue;
            if (item.ok) {
                await request("outbox", "readwrite", s => s.delete(item.id));
                sent++; lastErrors.delete(item.id);
            } else lastErrors.set(item.id, item.error);
        }
        setStatus(sent + " sincronizadas. " + (await ownRows()).length + " pendientes.");
    } catch {
        setStatus("No se pudo sincronizar. Las capturas siguen guardadas.");
    } finally {
        busy = false;
        await show();
    }
}
byId("prepare").addEventListener("click", async () => {
    if (!session || busy) return;
    busy = true;
    await show();
    try {
        const chosen = session.companies.find(item => item.id === Number(company.value));
        if (!chosen) return;
        if (profile && profile.company !== chosen.id && (await ownRows()).length)
            throw new Error("Sincronice las capturas pendientes antes de cambiar de empresa.");
        const catalog = await getJSON("catalog/" + chosen.id);
        profile = {...catalog, uid:session.uid, company:chosen.id, name:chosen.name};
        await request("profile", "readwrite", s => s.put(profile, "selected"));
        setStatus("Órdenes descargadas. Puede registrar labores sin internet.");
    } catch (error) { setStatus(error.message); }
    finally { busy = false; await show(); }
});
function toggle() {
    const needsSample = kind.value === "germination";
    byId("sample-fields").hidden = !needsSample;
    byId("sample").required = byId("germinated").required = needsSample;
    const needsWorkorder = kind.value in workKinds;
    byId("note-label").hidden = needsWorkorder;
    byId("note").required = !needsSample && !needsWorkorder;
    for (const key of Object.keys(workKinds)) {
        byId(key).disabled = byId(key).hidden = key !== kind.value;
    }
}
function formatDate(date) {
    return date.toISOString().slice(0,19).replace("T"," ");
}
function workDetail(kind, selected) {
    const number = id => Number(byId(id).value);
    if (kind === "workorder_time") {
        const start = new Date(byId("time-start").value);
        const end = new Date(byId("time-end").value);
        if (end <= start || end - start > 86400000) throw new Error("Revise la hora de inicio y fin.");
        const tray = number("tray"), quantity = number("tray-quantity");
        if (!!tray !== !!quantity) throw new Error("Indique el producto y la cantidad de bandejas.");
        return {employee:number("employee"), start:formatDate(start), end:formatDate(end),
            shift:number("time-shift"), loss:number("loss"), tray, tray_quantity:quantity, seeds_used:number("seeds-used")};
    }
    if (kind === "workorder_output") return {product:selected.output.id, quantity:number("output-quantity"),
        shift:number("output-shift"), hours:number("output-hours")};
    const component = selectedComponent();
    return {move:component.id, revision:component.revision, previous:component.quantity, quantity:number("component-quantity")};
}
order.addEventListener("change", () => { workorder.value = ""; showOrder(); });
workorder.addEventListener("change", () => {
    kind.value = "";
    showWorkorder();
});
byId("component").addEventListener("change", showComponent);
kind.addEventListener("change", toggle);
window.addEventListener("beforeinstallprompt", event => { event.preventDefault(); installPrompt = event; });
if (window.matchMedia("(display-mode: standalone)").matches) byId("install").hidden = true;
byId("install").addEventListener("click", async () => {
    if (installPrompt) {
        await installPrompt.prompt();
        installPrompt = null;
    } else {
        setStatus("En el menú del navegador elija Instalar aplicación o Añadir a pantalla de inicio.");
    }
});
company.addEventListener("change", show);
byId("sync").addEventListener("click", sync);
byId("capture").addEventListener("submit", async event => {
    event.preventDefault();
    if (saving || !profile || (session && (session.uid !== profile.uid
            || !session.companies.some(item => item.id === profile.company)))) return;
    const chosen = selectedOrder();
    const selected = selectedWorkorder();
    const needsWorkorder = kind.value in workKinds;
    if (!chosen || (needsWorkorder && !selected)) return;
    const sample = kind.value === "germination" ? Number(byId("sample").value) : 0;
    const germinated = kind.value === "germination" ? Number(byId("germinated").value) : 0;
    if (germinated > sample) { setStatus("Las germinadas no pueden superar la muestra."); return; }
    saving = true;
    try {
        const detail = needsWorkorder ? workDetail(kind.value, selected) : undefined;
        await request("outbox", "readwrite", s => s.add({
            id:crypto.randomUUID(), uid:profile.uid, company:profile.company,
            order_id:chosen.id, order_name:chosen.name, kind:kind.value, sample, germinated,
            performed_at:formatDate(new Date()), note:byId("note").value.trim(), detail,
            workorder_id:needsWorkorder ? selected.id : undefined, workorder_name:needsWorkorder ? selected.name : undefined,
        }));
        byId("sample").value = byId("germinated").value = byId("note").value = "";
        setStatus("Captura guardada en el dispositivo.");
        for (const id of ["time-start", "time-end", "tray-quantity", "output-quantity", "output-hours"])
            byId(id).value = "";
        await show();
    } catch (error) {
        setStatus(error instanceof DOMException ? "No se pudo guardar. Revise el almacenamiento del navegador." : error.message);
    } finally { saving = false; }
});
try {
    db = await openStore();
    profile = await request("profile", "readonly", s => s.get("selected"));
    toggle();
    await reconnect();
    if ("serviceWorker" in navigator) {
        try { await navigator.serviceWorker.register("/nursery-offline/sw.js"); }
        catch { setStatus("Sin caché de la aplicación. Mantenga esta pestaña abierta durante el piloto."); }
    }
    window.addEventListener("offline", reconnect);
    window.addEventListener("online", async () => { await reconnect(); await sync(); });
} catch { setStatus("El navegador no permite guardar capturas offline."); }
