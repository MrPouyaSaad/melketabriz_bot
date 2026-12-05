const statusMessage = document.querySelector("#visit-status");
const csrf = document.querySelector('meta[name="visit-csrf"]').content;

async function visitAction(id, action, payload) {
  const response = await fetch(`/api/org/visit-inbox/${encodeURIComponent(id)}/${action}`, {
    method: "POST",
    headers: {"X-CSRF-Token": csrf, "X-AI-Chat": "1", "Content-Type": "application/json"},
    body: JSON.stringify(payload),
  });
  if (!response.ok) throw new Error("Request rejected");
  return response.json();
}

for (const form of document.querySelectorAll("form[data-visit]")) {
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const button = form.querySelector("button");
    button.disabled = true;
    try {
      await visitAction(form.dataset.visit, "assignment", {advisor_tenant_id: Number(form.elements.advisor.value)});
      location.reload();
    } catch {
      statusMessage.textContent = "تخصیص انجام نشد. صفحه را تازه‌سازی و دوباره بررسی کنید.";
      button.disabled = false;
    }
  });
}

for (const button of document.querySelectorAll("button[data-contact]")) {
  button.addEventListener("click", async () => {
    const output = button.nextElementSibling;
    output.textContent = "";
    try {
      output.textContent = (await visitAction(button.dataset.contact, "contact", {})).phone;
    } catch {
      output.textContent = "شماره با رضایت معتبر در دسترس نیست.";
    }
  });
}
