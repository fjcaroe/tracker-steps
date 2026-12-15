const storageKey = "steps-maq-v1";
const status = document.querySelector("#status");
const form = document.querySelector("form");
const login = document.querySelector("#login");
const companyId = new URLSearchParams(location.search).get("company_id");
const companyQuery = companyId ? `?company_id=${encodeURIComponent(companyId)}` : "";
login.href = `/web/login?redirect=${encodeURIComponent(`/steps-maq${companyQuery}`)}`;
const sync = document.querySelector("#sync");
const refresh = document.querySelector("#refresh");
const fields = form.elements;
const numberFormat = new Intl.NumberFormat("es-CL", { maximumFractionDigits: 3 });

function readState() {
  try {
    return JSON.parse(localStorage.getItem(storageKey)) ?? { masters: null, queue: [] };
  } catch {
    return { masters: null, queue: [] };
  }
}

let state = readState();
let masters = state.masters;
let busy = false;

function saveState(next) {
  localStorage.setItem(storageKey, JSON.stringify(next));
  state = next;
}

function scope(record, session) {
  return record.company_id === session.company_id && record.user_id === session.user_id;
}

function select(name, entries) {
  const node = fields[name];
  const current = node.value;
  node.replaceChildren(new Option("Seleccionar", ""), ...entries.map(
    (entry) => new Option(entry.name, String(entry.id)),
  ));
  if (entries.some((entry) => String(entry.id) === current)) node.value = current;
}

function populateWorkorders() {
  select("workorder_id", (masters?.workorders ?? []).filter(
    (order) => order.productionId === Number(fields.production_id.value),
  ));
}

function renderPending() {
  const entries = masters ? state.queue.filter((record) => scope(record, masters)) : [];
  sync.disabled = busy || !navigator.onLine || entries.length === 0;
  document.querySelector("#pending").replaceChildren(...entries.map((record) => {
    const row = document.createElement("li");
    row.textContent = [record.date, record.machineName, record.error].filter(Boolean).join(" · ");
    return row;
  }));
}

function renderMasters() {
  form.hidden = !masters;
  document.querySelector("#company").textContent = masters?.company_name ?? "";
  if (masters) {
    fields.date.value ||= masters.today;
    select("vehicle_id", masters.machines);
    select("operator_id", masters.operators);
    select("labor_id", masters.labors);
    select("production_id", masters.productions);
    populateWorkorders();
  }
  renderPending();
}

async function requestMasters() {
  const result = await fetch(`/steps-maq/masters${companyQuery}`, { cache: "no-store", credentials: "same-origin" });
  if (!result.ok || result.redirected || !result.headers.get("content-type")?.includes("application/json")) {
    masters = null;
    login.hidden = false;
    renderMasters();
    throw new Error("Inicie sesión con acceso a Steps MAQ.");
  }
  return result.json();
}

async function downloadMasters() {
  try {
    const { csrf_token: token, ...snapshot } = await requestMasters();
    const wasSame = masters && scope(masters, snapshot);
    saveState({ ...state, masters: snapshot });
    if (!wasSame) form.reset();
    masters = snapshot;
    login.hidden = true;
    status.textContent = "Maestros disponibles sin conexión.";
    renderMasters();
    return token;
  } catch (error) {
    status.textContent = navigator.onLine ? error.message : "Sin conexión. Puede guardar registros en este equipo.";
    return null;
  }
}

form.addEventListener("input", () => {
  const machine = masters?.machines.find((entry) => entry.id === Number(fields.vehicle_id.value));
  const hours = fields.hours.valueAsNumber;
  document.querySelector("#fuel-estimate").textContent = machine && hours > 0
    ? `Consumo teórico ${numberFormat.format(machine.litresPerHour * hours)} L` : "";
});

fields.production_id.addEventListener("change", populateWorkorders);
fields.vehicle_id.addEventListener("change", () => {
  const vehicle = masters?.machines.find((entry) => entry.id === Number(fields.vehicle_id.value));
  fields.fuel_open.value = vehicle?.tankLitres ?? "";
});
form.addEventListener("submit", (event) => {
  event.preventDefault();
  if (!masters) return;
  const payload = { id: crypto.randomUUID(), company_id: masters.company_id, user_id: masters.user_id,
    date: fields.date.value, machineName: fields.vehicle_id.selectedOptions[0].textContent };
  for (const key of ["vehicle_id", "operator_id", "labor_id", "production_id", "workorder_id"]) {
    payload[key] = Number(fields[key].value);
  }
  for (const key of ["odometer_start", "odometer_end", "hours", "fuel_open", "fuel_fill", "fuel_close"]) {
    payload[key] = fields[key].value === "" ? (key === "fuel_fill" ? 0 : null) : fields[key].valueAsNumber;
  }
  if (payload.odometer_end < payload.odometer_start) {
    status.textContent = "El horómetro final debe ser igual o mayor al inicial.";
    return;
  }
  try {
    saveState({ ...state, queue: [...state.queue, payload] });
    form.reset();
    renderMasters();
    status.textContent = "Registro guardado en este equipo.";
  } catch {
    status.textContent = "El navegador no pudo guardar el registro. El formulario sigue abierto.";
  }
});

sync.addEventListener("click", async () => {
  if (busy) return;
  busy = true;
  renderPending();
  try {
    const token = await downloadMasters();
    if (!token) return;
    const pending = state.queue.filter((record) => scope(record, masters));
    let sent = 0;
    for (const record of pending) {
      const response = await fetch("/steps-maq/sync", {
        method: "POST", credentials: "same-origin",
        body: new URLSearchParams({ csrf_token: token, payload: JSON.stringify(record) }),
      });
      const result = await response.json();
      if (response.ok && result.id) {
        saveState({ ...state, queue: state.queue.filter((entry) => entry.id !== record.id) });
        sent += 1;
      } else {
        saveState({ ...state, queue: state.queue.map((entry) => entry.id === record.id
          ? { ...entry, error: result.error } : entry) });
      }
    }
    status.textContent = `Enviados a Horas Máquina: ${sent} de ${pending.length}.`;
  } catch {
    status.textContent = "El envío se interrumpió. Los registros pendientes siguen guardados.";
  } finally {
    busy = false;
    renderPending();
  }
});

refresh.addEventListener("click", downloadMasters);
window.addEventListener("online", renderPending);
window.addEventListener("offline", () => {
  status.textContent = "Sin conexión. Puede guardar registros en este equipo.";
  renderPending();
});
window.addEventListener("storage", (event) => {
  if (event.key === storageKey) {
    state = readState();
    if (!masters || !state.masters || !scope(masters, state.masters)) {
      masters = null;
      status.textContent = "La sesión cambió. Vuelva a descargar los maestros.";
      renderMasters();
    } else {
      renderPending();
    }
  }
});
renderMasters();
if (navigator.onLine) downloadMasters();
if ("serviceWorker" in navigator) navigator.serviceWorker.register("./sw.js").catch(() => {
  status.textContent = "No se pudo habilitar la apertura sin conexión en este navegador.";
});
