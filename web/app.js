const S = {
  offers: [], mailboxes: [], stats: {}, handovers: [], window: { open: false, note: "" },
  stage: "found", rows: [], selected: new Set(), current: null, offerId: null, busy: false,
};

const COUNTRIES = ["United States", "United Kingdom", "Canada", "Australia", "Germany",
  "France", "Netherlands", "Switzerland", "Austria", "Czechia", "Slovakia", "Ireland",
  "Spain", "Italy", "Poland", "Sweden", "Norway", "Denmark", "Finland", "New Zealand",
  "Singapore", "United Arab Emirates"];

const $ = (id) => document.getElementById(id);
const esc = (v) => String(v == null ? "" : v).replace(/[&<>"']/g, (c) => (
  { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

async function api(path, opts) {
  const res = await fetch(path, opts);
  let data = {};
  try { data = await res.json(); } catch (e) { data = { ok: false, error: "Bad response" }; }
  if (!res.ok || data.ok === false) throw new Error(data.error || ("HTTP " + res.status));
  return data;
}

function post(path, body) {
  return api(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body || {}),
  });
}

let toastTimer = null;
function toast(text, isError) {
  const el = $("toast");
  el.textContent = text;
  el.className = "toast" + (isError ? " err" : "");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.add("hidden"), 4200);
}

function scoreClass(tier) {
  return { A: "a", B: "b", C: "c", D: "d" }[tier] || "c";
}

function currentOffer() {
  return S.offers.find((o) => String(o.id) === String(S.offerId));
}

function offerShort(name) {
  return String(name || "").split(" - ")[0];
}

async function boot() {
  COUNTRIES.forEach((c) => {
    const opt = document.createElement("option");
    opt.value = c; opt.textContent = c;
    $("f-country").appendChild(opt);
  });
  try {
    await refreshState();
    const params = new URLSearchParams(location.search);
    const wanted = params.get("offer");
    const saved = localStorage.getItem("affiliate_offer");
    const first = S.offers.find((o) => String(o.id) === wanted)
      || S.offers.find((o) => String(o.id) === saved) || S.offers[0];
    if (first) {
      S.offerId = first.id;
      $("offer-select").value = String(first.id);
    }
    renderStages();
    renderHandovers();
    await loadCandidates();
    const candidate = params.get("candidate");
    if (candidate) await openCandidate(Number(candidate));
  } catch (e) {
    toast(e.message, true);
  }
}

async function refreshState() {
  const data = await api("/api/state");
  S.offers = data.offers || [];
  S.mailboxes = data.mailboxes || [];
  S.mailboxTotal = data.mailbox_total || 0;
  S.mailboxReady = data.mailbox_ready || 0;
  S.stats = data.stats || {};
  S.handovers = data.handovers || [];
  S.window = data.window || { open: false, note: "" };
  renderOffers();
  renderWindow();
  renderStages();
  renderHandovers();
  renderActivity(data.activity || []);
  const missing = data.missing || [];
  const banner = $("missing");
  if (missing.length) {
    banner.innerHTML = "Cannot reach: " + missing.map((m) => esc(m.what) + " (" + esc(m.path) + ")").join(", ");
    banner.classList.remove("hidden");
  } else {
    banner.classList.add("hidden");
  }
}

function renderOffers() {
  const sel = $("offer-select");
  const keep = String(S.offerId || "");
  sel.innerHTML = S.offers.map((o) =>
    `<option value="${o.id}">${esc(offerShort(o.name))}${o.active ? "" : " (inactive)"}</option>`).join("");
  if (keep && S.offers.some((o) => String(o.id) === keep)) sel.value = keep;
}

function renderWindow() {
  const pill = $("window-pill");
  if (S.window.open) {
    pill.className = "pill ok";
    pill.textContent = "sending window open";
  } else {
    pill.className = "pill warn";
    pill.textContent = S.window.note || "sending window closed";
  }
  pill.title = S.mailboxReady
    ? `${S.mailboxReady} of ${S.mailboxTotal} active mailboxes have a password saved`
    : "No active mailbox has a password saved";
}

function countStage(names) {
  const byOffer = (S.stats.by_offer || {})[String(S.offerId)] || {};
  return names.reduce((n, name) => n + (byOffer[name] || 0), 0);
}

function renderStages() {
  $("count-found").textContent = countStage(["found"]);
  $("count-qualified").textContent = countStage(["qualified"]);
  $("count-engage").textContent = countStage(["approved", "engaged"]);
  $("count-referred").textContent = countStage(["referred"]);
  document.querySelectorAll(".stage-card").forEach((card) => {
    card.classList.toggle("active", card.dataset.stage === S.stage);
  });
}

async function loadCandidates() {
  const params = new URLSearchParams({ stage: S.stage, offer_id: S.offerId, limit: "400" });
  const q = $("q").value.trim();
  if (q) params.set("q", q);
  const data = await api("/api/candidates?" + params.toString());
  S.rows = data.candidates || [];
  S.selected.clear();
  renderTable();
}

function renderTable() {
  const body = $("leads-body");
  $("list-title").textContent = {
    found: "New leads", qualified: "Qualified leads", engage: "Approved and engaged",
    referred: "Referred leads", rejected: "Rejected", all: "All leads",
  }[S.stage] || "Leads";
  $("list-sub").textContent = currentOffer() ? offerShort(currentOffer().name) : "Pick an offer";
  $("table-note").textContent = S.rows.length + " leads shown" +
    (S.selected.size ? " - " + S.selected.size + " selected" : "");
  if (!S.rows.length) {
    body.innerHTML = `<tr><td colspan="8" class="empty">No leads in this stage yet. Pull new ones with Find leads.</td></tr>`;
    return;
  }
  body.innerHTML = S.rows.map((c) => {
    const selected = S.selected.has(c.id);
    return `<tr data-id="${c.id}" class="${selected ? "selected" : ""}">
      <td><input type="checkbox" class="row-check" data-id="${c.id}" ${selected ? "checked" : ""}></td>
      <td><span class="score ${scoreClass(c.tier)}">${c.score || 0}</span></td>
      <td class="co">${esc(c.company || "-")}<small>${esc(c.domain || "")}</small></td>
      <td class="contact">${esc(c.person || "no name")}<small>${esc(c.title || "")}</small></td>
      <td class="email">${esc(c.email)}</td>
      <td>${Math.round((c.fit || 0) * 100)}%</td>
      <td><span class="tag ${esc(c.stage)}">${esc(c.stage)}</span></td>
      <td>${c.email_body ? '<span class="ready">ready</span>' : '<span class="ready no">-</span>'}</td>
    </tr>`;
  }).join("");
  body.querySelectorAll("tr[data-id]").forEach((tr) => {
    tr.addEventListener("click", (ev) => {
      if (ev.target.classList.contains("row-check")) return;
      openCandidate(Number(tr.dataset.id));
    });
  });
  body.querySelectorAll(".row-check").forEach((box) => {
    box.addEventListener("change", () => {
      const id = Number(box.dataset.id);
      if (box.checked) S.selected.add(id); else S.selected.delete(id);
      renderTable();
    });
  });
}

async function openCandidate(id) {
  try {
    const data = await api("/api/candidate?id=" + id);
    S.current = data.candidate;
    renderDrawer();
  } catch (e) { toast(e.message, true); }
}

function renderDrawer() {
  const c = S.current;
  if (!c) return;
  $("drawer").classList.remove("hidden");
  $("d-company").textContent = c.company || c.domain || c.email;
  $("d-meta").textContent = [c.industry, c.size, c.city, c.country].filter(Boolean).join(" · ");
  const sc = $("d-score");
  sc.textContent = c.score || 0;
  sc.className = "score big " + scoreClass(c.tier);
  $("d-tier").textContent = "Tier " + (c.tier || "-");
  $("d-stage").textContent = c.stage;
  $("d-reasons").innerHTML = (c.score_reasons || []).slice(0, 6).map((r) => `<span class="tag">${esc(r)}</span>`).join("");
  $("d-blockers").innerHTML = (c.blockers || []).map((b) => `<span class="tag">${esc(b)}</span>`).join("");
  const facts = [
    ["Email", c.email], ["Person", c.person || "-"], ["Title", c.title || "-"],
    ["Domain", c.domain || "-"], ["Signal", c.signal || "-"],
    ["Why", c.reason || "-"], ["Source", c.source + (c.source_id ? " #" + c.source_id : "")],
    ["Fit / pain", `${Math.round((c.fit || 0) * 100)}% / ${Math.round((c.pain || 0) * 100)}%`],
  ];
  $("d-facts").innerHTML = facts.map(([k, v]) => `<dt>${esc(k)}</dt><dd>${esc(v)}</dd>`).join("");
  $("d-subject").value = c.email_subject || "";
  $("d-body").value = c.email_body || "";
  updateWords();
  $("d-send-note").textContent = sendNote(c);
  $("d-events").innerHTML = (c.events || []).map((e) => {
    const when = new Date(e.ts * 1000).toLocaleString();
    return `<li><b>${esc(e.kind)}</b> ${esc(e.detail || "")}<br><span class="small-text">${esc(when)}</span></li>`;
  }).join("") || '<li>No events yet.</li>';
}

function sendNote(c) {
  const preview = c.send_preview || {};
  if (preview.ok === false) return preview.error || "";
  const box = preview.mailbox;
  const parts = [];
  if (box) parts.push("From " + (box.from_email || box.name) + " (" + (preview.mailbox_note || "") + ")");
  if (preview.window_open === false) parts.push(preview.window_note);
  return parts.join(" · ");
}

function updateWords() {
  const text = $("d-body").value.trim();
  const n = text ? text.split(/\s+/).filter(Boolean).length : 0;
  const pill = $("d-words");
  pill.textContent = n + " words";
  pill.className = "pill small " + (n > 120 ? "warn" : n ? "ok" : "");
}

function selectedIds() {
  return Array.from(S.selected);
}

async function findLeads() {
  if (S.busy) return;
  S.busy = true;
  $("btn-find").disabled = true;
  try {
    const filters = {
      country: $("f-country").value,
      size: $("f-size").value,
      industry: $("f-industry").value.trim(),
      person_only: $("f-person").checked,
      no_role_email: $("f-direct").checked,
    };
    const data = await post("/api/find", {
      offer_id: Number(S.offerId),
      limit: Number($("f-limit").value) || 60,
      filters,
    });
    toast(data.inserted
      ? `Pulled ${data.inserted} new leads - press Qualify all to score them`
      : (data.message || "No new leads matched."));
    S.stage = "found";
    await refreshState();
    await loadCandidates();
  } catch (e) { toast(e.message, true); }
  finally { S.busy = false; $("btn-find").disabled = false; }
}

async function rescore() {
  try {
    const data = await post("/api/qualify", { offer_id: Number(S.offerId) });
    toast(`Qualified ${data.rescored} leads`);
    S.stage = "qualified";
    renderStages();
    await refreshState();
    await loadCandidates();
  } catch (e) { toast(e.message, true); }
}

async function checkReplies() {
  if (!confirm("Read the inboxes of mailboxes that already sent, and mark replies and bounces?")) return;
  try {
    const data = await post("/api/replies", { days: 14 });
    const note = data.errors && data.errors.length ? ` - ${data.errors[0]}` : "";
    toast(`Checked ${data.mailboxes} inboxes: ${data.replied} replies, ${data.bounced} bounces${note}`,
      Boolean(data.errors && data.errors.length));
    await refreshState();
    await loadCandidates();
  } catch (e) { toast(e.message, true); }
}

async function composeSelected() {
  const ids = selectedIds();
  if (!ids.length) { toast("Select leads first.", true); return; }
  try {
    const data = await post("/api/compose", { ids });
    toast(`Composed ${data.composed} emails` + (data.errors.length ? `, ${data.errors.length} failed` : ""));
    await refreshState();
    await loadCandidates();
    if (S.current && ids.includes(S.current.id)) await openCandidate(S.current.id);
  } catch (e) { toast(e.message, true); }
}

async function approveSelected() {
  const ids = selectedIds();
  if (!ids.length) { toast("Select leads first.", true); return; }
  try {
    const data = await post("/api/approve", { ids });
    toast(`Approved ${data.approved} leads`);
    await refreshState();
    await loadCandidates();
  } catch (e) { toast(e.message, true); }
}

async function sendSelected() {
  const ids = selectedIds();
  if (!ids.length) { toast("Select leads first.", true); return; }
  const count = ids.length;
  const warn = S.window.open ? "" : `\n\nWarning: ${S.window.note}`;
  if (!confirm(`Send ${count} email${count === 1 ? "" : "s"} now?${warn}`)) return;
  let sent = 0; const errors = [];
  for (const id of ids) {
    try {
      const data = await post("/api/send", { id, confirm: true, force: !S.window.open });
      if (data.sent) sent += 1;
    } catch (e) { errors.push(e.message); }
    $("table-note").textContent = `Sending ${sent + errors.length}/${count}...`;
  }
  toast(`Sent ${sent} of ${count}` + (errors.length ? ` - ${errors[0]}` : ""), errors.length > 0);
  S.stage = "engage";
  await refreshState();
  await loadCandidates();
  if (S.current) await openCandidate(S.current.id);
}

async function referOffer() {
  const offer = currentOffer();
  if (!offer) return;
  try {
    const preview = await api("/api/refer_preview?offer_id=" + offer.id);
    if (!preview.count) { toast("No approved or engaged leads to hand over yet.", true); return; }
    if (!confirm(`Create a handover CSV with ${preview.count} leads for ${offerShort(offer.name)}?`)) return;
    const data = await post("/api/refer", { offer_id: Number(offer.id) });
    toast(`Handover ${data.file} written with ${data.count} leads`);
    S.stage = "referred";
    await refreshState();
    await loadCandidates();
  } catch (e) { toast(e.message, true); }
}

function renderHandovers() {
  const list = $("handover-list");
  const rows = S.handovers.filter((h) => String(h.offer_id) === String(S.offerId));
  if (!rows.length) { list.innerHTML = '<li class="empty">None yet for this offer.</li>'; return; }
  list.innerHTML = rows.map((h) => {
    const when = new Date(h.created_ts * 1000).toLocaleString();
    const name = String(h.path || "").split(/[\\/]/).pop();
    return `<li><span><a href="/api/download?name=${encodeURIComponent(name)}">${esc(name)}</a>
      <span class="muted"> · ${h.count} leads</span></span><span class="muted">${esc(when)}</span></li>`;
  }).join("");
}

function renderActivity(items) {
  const list = $("activity-list");
  if (!items.length) { list.innerHTML = '<li class="empty">Nothing yet.</li>'; return; }
  list.innerHTML = items.map((e) => {
    const when = new Date(e.ts * 1000).toLocaleString();
    return `<li><span><b>${esc(e.kind)}</b> ${esc(e.company || e.email || "")}
      <span class="muted">${esc((e.detail || "").slice(0, 70))}</span></span>
      <span class="muted">${esc(when)}</span></li>`;
  }).join("");
}

async function saveEmail() {
  if (!S.current) return;
  try {
    const data = await post("/api/update_email", {
      id: S.current.id, subject: $("d-subject").value, body: $("d-body").value,
    });
    toast("Email saved - " + data.words + " words");
    S.current.email_subject = $("d-subject").value;
    S.current.email_body = $("d-body").value;
    updateWords();
    await loadCandidates();
  } catch (e) { toast(e.message, true); }
}

async function drawerAction(kind) {
  if (!S.current) return;
  const id = S.current.id;
  try {
    if (kind === "compose") {
      await post("/api/compose", { ids: [id] });
      toast("Email composed");
    } else if (kind === "approve") {
      await post("/api/approve", { ids: [id] });
      toast("Approved");
    } else if (kind === "send") {
      const note = sendNote(S.current);
      if (!confirm(`Send this email to ${S.current.email}?\n\n${note}`)) return;
      const data = await post("/api/send", { id, confirm: true, force: !S.window.open });
      toast(data.sent ? "Sent to " + S.current.email : "Not sent");
    } else if (kind === "suppress") {
      if (!confirm("Suppress " + S.current.email + " and reject this lead?")) return;
      await post("/api/suppress", { id, email: S.current.email, reason: "manual" });
      toast("Suppressed");
    }
    await refreshState();
    await loadCandidates();
    await openCandidate(id);
  } catch (e) { toast(e.message, true); }
}

document.addEventListener("DOMContentLoaded", () => {
  $("offer-select").addEventListener("change", (e) => {
    S.offerId = Number(e.target.value);
    localStorage.setItem("affiliate_offer", String(S.offerId));
    renderStages();
    renderHandovers();
    loadCandidates().catch((err) => toast(err.message, true));
  });
  document.querySelectorAll(".stage-card").forEach((card) => {
    card.addEventListener("click", () => {
      S.stage = card.dataset.stage;
      renderStages();
      loadCandidates().catch((err) => toast(err.message, true));
    });
  });
  $("btn-find").addEventListener("click", findLeads);
  $("btn-qualify").addEventListener("click", rescore);
  $("btn-replies").addEventListener("click", checkReplies);
  $("btn-compose").addEventListener("click", composeSelected);
  $("btn-approve").addEventListener("click", approveSelected);
  $("btn-send").addEventListener("click", sendSelected);
  $("btn-refer").addEventListener("click", referOffer);
  $("select-all").addEventListener("change", (e) => {
    S.selected.clear();
    if (e.target.checked) S.rows.forEach((c) => S.selected.add(c.id));
    renderTable();
  });
  let searchTimer = null;
  $("q").addEventListener("input", () => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => loadCandidates().catch((err) => toast(err.message, true)), 250);
  });
  $("d-close").addEventListener("click", () => { $("drawer").classList.add("hidden"); S.current = null; });
  $("d-compose").addEventListener("click", () => drawerAction("compose"));
  $("d-approve").addEventListener("click", () => drawerAction("approve"));
  $("d-send").addEventListener("click", () => drawerAction("send"));
  $("d-suppress").addEventListener("click", () => drawerAction("suppress"));
  $("d-save").addEventListener("click", saveEmail);
  $("d-body").addEventListener("input", updateWords);
  boot();
});
