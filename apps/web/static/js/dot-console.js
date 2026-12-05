const byId = (id) => document.getElementById(id);
let role;
let current;
let draft;

async function api(path, method = "GET", data) {
  const response = await fetch("/dot-console" + path, {
    method, cache: "no-store",
    headers: {"Content-Type": "application/json", "X-Dot-Console": "1"},
    body: data === undefined ? undefined : JSON.stringify(data),
  });
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    throw new Error(`خطا ${response.status}${typeof body.detail === "string" ? ": " + body.detail : ""}`);
  }
  return response.json();
}

function action(element, eventName, work) {
  element.addEventListener(eventName, async (event) => {
    event.preventDefault();
    const button = event.submitter || (element instanceof HTMLButtonElement ? element : null);
    if (button) button.disabled = true;
    byId("status").textContent = "در حال انجام…";
    try { byId("status").textContent = await work(event) || "انجام شد."; }
    catch (error) { byId("status").textContent = error.message; }
    finally { if (button) button.disabled = false; }
  });
}

async function load() {
  const data = await api("/missions");
  role = data.role;
  byId("login").hidden = true;
  byId("workspace").hidden = false;
  byId("role").textContent = role;
  byId("organization-link").hidden = role !== "CEO";
  byId("create").hidden = role !== "CEO";
  if (!byId("create").elements.codes.value) byId("create").elements.codes.value = data.codes.join(", ");
  byId("missions").replaceChildren();
  for (const mission of data.items) {
    const item = document.createElement("li");
    const button = document.createElement("button");
    button.textContent = `${mission.title} — ${mission.status} — ${mission.id}`;
    action(button, "click", () => detail(mission.id));
    item.append(button);
    byId("missions").append(item);
  }
}

async function detail(id) {
  current = await api("/missions/" + id);
  byId("detail").hidden = false;
  byId("title").textContent = current.title;
  byId("brief").textContent = current.brief;
  byId("history").textContent = JSON.stringify({status: current.status, filing: current.filing, history: current.history}, null, 2);
  byId("properties").hidden = role !== "FILING_MANAGER";
  byId("listings").hidden = true;
  byId("report").hidden = role !== "FILING_MANAGER" || !["queued", "running", "changes_requested"].includes(current.status);
  byId("review").hidden = role !== "CEO" || current.status !== "completed";
}

action(byId("login"), "submit", async () => {
  const form = byId("login");
  const payload = Object.fromEntries(new FormData(form));
  form.elements.password.value = "";
  const session = await api("/login", "POST", payload);
  if (session.role === "ORG_MEMBER") {
    location.assign(session.operations_path || "/dot-console/organization");
    return;
  }
  await load();
});
action(byId("logout"), "click", async () => { await api("/logout", "POST"); location.reload(); });
action(byId("reload"), "click", load);
action(byId("create"), "submit", async () => {
  const form = byId("create");
  const {title, brief, codes, criteria} = Object.fromEntries(new FormData(form));
  const signature = JSON.stringify([title, brief, codes, criteria]);
  if (draft?.signature !== signature) {
    draft = {signature, payload: {assignee: "FILING_MANAGER", title, brief,
      request_key: "dotbridge-" + crypto.randomUUID(), filing: {
        codes: codes.split(",").map((code) => code.trim()), priority: "normal",
        deadline: new Date(Date.now() + 86400000).toISOString(), acceptance_criteria: criteria}}};
  }
  const result = await api("/missions", "POST", draft.payload);
  form.elements.title.value = "";
  form.elements.brief.value = "";
  form.elements.criteria.value = "";
  await load();
  await detail(result.id);
  return "مأموریت ثبت شد: " + result.id;
});
action(byId("properties"), "click", async () => {
  byId("listings").textContent = JSON.stringify(await api(`/missions/${current.id}/properties`), null, 2);
  byId("listings").hidden = false;
});
action(byId("report"), "submit", async () => {
  const id = current.id;
  const {gaps, advice} = Object.fromEntries(new FormData(byId("report")));
  const evidence = Object.fromEntries(current.filing.codes.map((code) => [code, {}]));
  await api(`/missions/${id}/report`, "POST", {revision: current.revision, evidence, gaps, advice});
  await load();
  await detail(id);
  return "گزارش برای CEO ثبت شد.";
});
action(byId("review"), "submit", async (event) => {
  const id = current.id;
  await api(`/missions/${id}/review`, "POST", {revision: current.revision,
    decision: event.submitter.value, feedback: byId("review").elements.feedback.value});
  await load();
  await detail(id);
});
load().catch(() => {});
