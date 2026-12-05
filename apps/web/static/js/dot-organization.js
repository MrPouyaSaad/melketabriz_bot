const feedback = document.getElementById("status");
const chart = document.getElementById("chart");
const form = document.getElementById("member-add");

async function request(path, data, method = data === undefined ? "GET" : "POST") {
  const res = await fetch("/dot-console" + path, {
    method,
    headers: {"Content-Type": "application/json", "X-Dot-Console": "1"},
    body: data === undefined ? undefined : JSON.stringify(data),
  });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(`خطا ${res.status}: ${body.detail || "درخواست رد شد"}`);
  }
  return res.json();
}

async function action(work) {
  try { await work(); feedback.textContent = "انجام شد."; }
  catch (error) { feedback.textContent = error.message; }
}

function option(value, label) { return new Option(label, value); }

async function render() {
  const view = await request("/organization/chart");
  const ceo = view.viewer.kind === "ceo";
  document.getElementById("initialize-units").hidden = !ceo || view.units.length >= 6;
  const names = new Map(view.members.map((person) => [person.id, person.display_name]));
  chart.replaceChildren();
  for (const unit of [{id: null, name: "CEO", active: true}, ...view.units]) {
    const group = document.createElement("li");
    group.textContent = unit.name + (unit.active ? "" : " — غیرفعال");
    if (ceo && unit.id !== null) {
      const name = document.createElement("input");
      name.value = unit.name;
      name.maxLength = 100;
      name.setAttribute("aria-label", "نام واحد " + unit.name);
      const active = document.createElement("select");
      active.setAttribute("aria-label", "وضعیت واحد " + unit.name);
      active.replaceChildren(option("true", "فعال"), option("false", "غیرفعال"));
      active.value = String(unit.active);
      const save = document.createElement("button");
      save.textContent = "ذخیره واحد";
      save.onclick = () => action(async () => {
        await request("/organization/units/" + encodeURIComponent(unit.id),
          {name: name.value, active: active.value === "true"}, "PUT");
        await render();
      });
      group.append(name, active, save);
    }
    const people = document.createElement("ul");
    for (const person of view.members.filter((entry) => entry.unit_id === unit.id)) {
      const item = document.createElement("li");
      item.textContent = `${person.display_name} — ${person.position} — ${person.active ? "فعال" : "غیرفعال"}`
        + (person.manager_id ? " — مدیر: " + (names.get(person.manager_id) || "خارج از نمای شما") : "");
      if (ceo && person.kind !== "ceo" && person.active) {
        const select = document.createElement("select");
        select.setAttribute("aria-label", "مدیر مستقیم " + person.display_name);
        const managers = view.members.filter((entry) => entry.active &&
          entry.kind === (person.kind === "manager" ? "ceo" : "manager"));
        select.replaceChildren(...managers.map((entry) => option(entry.id, entry.display_name)));
        select.value = person.manager_id;
        const save = document.createElement("button");
        save.textContent = "تغییر مدیر";
        save.onclick = () => action(async () => {
          await request(`/organization/members/${person.id}/manager`, {manager_id: select.value});
          await render();
        });
        const disable = document.createElement("button");
        disable.textContent = "غیرفعال‌کردن";
        disable.onclick = () => action(async () => {
          await request(`/organization/members/${person.id}/deactivate`, {});
          await render();
        });
        item.append(select, save, disable);
      }
      people.append(item);
    }
    group.append(people);
    if (ceo || unit.id !== null) chart.append(group);
  }
  form.hidden = !ceo;
  if (!ceo) return;
  const accounts = (await request("/organization/eligible-accounts")).items;
  form.elements.account_id.replaceChildren(option("", "انتخاب حساب آزمایشی"),
    ...accounts.map((entry) => option(entry.id, entry.display_name || entry.username)));
  form.elements.unit_id.replaceChildren(...view.units.filter((unit) => unit.active).map((unit) => option(unit.id, unit.name)));
  const refreshManagers = () => {
    const kind = form.elements.kind.value;
    const unit = form.elements.unit_id.value;
    form.elements.manager_id.replaceChildren(...view.members.filter((entry) => entry.active &&
      (kind === "manager" ? entry.kind === "ceo" : entry.kind === "manager" && entry.unit_id === unit))
      .map((entry) => option(entry.id, entry.display_name)));
  };
  form.elements.kind.onchange = form.elements.unit_id.onchange = refreshManagers;
  refreshManagers();
}

form.onsubmit = (event) => {
  event.preventDefault();
  action(async () => {
    const data = Object.fromEntries(new FormData(form));
    data.account_id = Number(data.account_id);
    await request("/organization/members", data);
    form.reset();
    await render();
  });
};
document.getElementById("initialize-units").onclick = () => action(async () => {
  await request("/organization/units/initialize", {});
  await render();
});
document.getElementById("logout").onclick = () => action(async () => {
  await request("/logout", {});
  location.assign("/dot-console");
});
action(render);
