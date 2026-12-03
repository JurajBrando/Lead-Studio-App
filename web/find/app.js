const S = {
  tab: "find",
  status: null,
  offers: [],
  offer: "",
  brief: null,
  domain: "",
  items: [],
  total: 0,
  offset: 0,
  took: 0,
  busy: false,
  importing: false,
  searched: false,
  findStates: {},
  error: "",
  chat: { messages: [], busy: false, configured: null, provider: "", model: "", failed: false, offline: false },
  radar: null, radarOffer: "", radarSize: "", radarCountry: "", radarBusy: false, radarError: "",
  radarFilters: { industry: "", size: "", tech: "", title: "", country: "" },
  sources: [], lastReplyCheck: 0, checkingReplies: false, enrichBusy: false,
  warc: { job: null, jobId: "", busy: false, error: "", timer: null },
  hunt: { job: null, jobId: "", offer: "", size: "", country: "", limit: 25, busy: false, error: "", timer: null },
  outreach: { job: null, jobId: "", busy: false, error: "", forceOffer: false, timer: null },
  mail: { boxes: [], offers: [], llm: [], verifiers: [], window: null, sending: null, loaded: false, loading: false, q: "", inbox: null, inboxBusy: false, error: "", busy: "", notice: "" },
  comp: { rows: [], counts: {}, stage: "all", loaded: false, loading: false, error: "" },
  rt: { brands: [], findings: [], busy: "", osm: null, treg: null, dns: null, keys: {},
        error: "", loaded: false },
  cand: null,
  imp: null,
  writer: null,
  min: false, readOffer: "",
  lan: [], canInstall: false,
  upg: { cat: "" },
};

const TABS = [
  ["find", "Find", '<circle cx="10" cy="10" r="6"/><path d="M14.5 14.5 19 19"/>'],
  ["upgrades", "Upgrades", '<path d="M10 2.5l2.2 4.5 5 .7-3.6 3.5.9 5-4.5-2.4-4.5 2.4.9-5L2.8 7.7l5-.7z"/>'],
  ["mail", "Settings", '<circle cx="10" cy="10" r="3"/><path d="M10 3v2M10 15v2M3 10h2M15 10h2M5 5l1.4 1.4M13.6 13.6 15 15M15 5l-1.4 1.4M6.4 13.6 5 15"/>'],
];

const FIND_STAGES = [
  ["all", "All"], ["contacted", "Contacted"], ["unsubscribe", "Unsubscribe"],
  ["not_interested", "Not Interested"], ["positive", "Positive Reply"],
  ["negative", "Negative Reply"], ["referred", "Referred"],
];

const $ = (id) => document.getElementById(id);
const esc = (v) => String(v == null ? "" : v).replace(/[&<>"']/g, (c) => (
  { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const num = (v) => Number(v || 0).toLocaleString("en-US");
const val = (id) => { const el = $(id); return el ? String(el.value || "").trim() : ""; };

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

function shortName(name) { return String(name || "").split(" - ")[0]; }

function offerIdOf(name) {
  const hit = S.offers.find((o) => o.name === name);
  return hit ? hit.id : 0;
}

function offerName(id) {
  const hit = S.offers.find((o) => String(o.id) === String(id));
  return hit ? hit.name : "";
}

function sizeLabel(value) {
  if (!value) return "";
  if (/^\d+$/.test(String(value))) return num(value) + " emp";
  return value;
}

function countsText(counts) {
  const parts = Object.keys(counts || {}).filter((k) => counts[k]).map((k) => counts[k] + " " + k);
  return parts.length ? parts.join(", ") : "nothing checked";
}

function verifyBadge(it) {
  const status = String(it.verify_status || "").toLowerCase();
  if (!status) return '<span class="verify unknown">not checked</span>';
  const label = { valid: "valid", risky: "risky", invalid: "invalid", unknown: "unknown" }[status] || status;
  return '<span class="verify ' + esc(status) + '" title="' + esc(it.verify_detail || "") + '">' + esc(label) + "</span>";
}

function offerOptions(selected) {
  return S.offers.map((o) => '<option value="' + esc(o.name) + '"' +
    (o.name === selected ? " selected" : "") + ">" + esc(shortName(o.name)) + "</option>").join("");
}

function sizeOptions(selected) {
  return [["", "Any size"], ["small", "Small (1-50)"], ["mid", "Mid (50-500)"], ["large", "Large (500+)"]]
    .map((x) => '<option value="' + x[0] + '"' + (x[0] === (selected || "") ? " selected" : "") + ">" + x[1] + "</option>").join("");
}

async function boot() {
  const [status, offers, chat, lan] = await Promise.all([
    api("/api/find/status").catch((e) => ({ ok: false, exists: false, path: "", error: e.message })),
    api("/api/find/offers").catch((e) => ({ items: [], error: e.message })),
    api("/api/chat/status").catch(() => ({})),
    api("/api/lan").catch(() => ({ urls: [] })),
  ]);
  try {
    S.status = status;
    S.offers = offers.items || [];
    S.lan = lan.urls || [];
    if (offers.error) S.error = offers.error;
    S.chat.configured = chat.configured !== false;
    S.chat.provider = chat.provider || "";
    S.chat.model = chat.model || "";
    const saved = localStorage.getItem("ls_offer") || "";
    if (saved && S.offers.some((o) => o.name === saved)) S.offer = saved;
    const first = S.offers[0] ? S.offers[0].name : "";
    S.radarOffer = S.offer || first;
    S.hunt.offer = S.radarOffer;
    S.brief = S.offer ? { offer: S.offer, size: "", country: "" } : null;
    $("source-line").textContent = status.exists
      ? num(status.rows) + " rows - " + num(status.domains) + " companies - HF linked"
      : "company table not found";
  } catch (e) {
    S.error = e.message;
  }
  render();
  if (S.offer) loadCompanies();
  loadSources();
  loadTools(true);
  syncFilesQuiet();
}

function render() {
  renderTabbar();
  const app = $("app");
  if (!S.status) {
    app.innerHTML = '<div class="loading"><span class="spin"></span>Reading the company table...</div>';
    renderSheet();
    return;
  }
  if (!S.status.exists) {
    app.innerHTML = '<div class="callout"><strong>The company table is not there.</strong>' +
      '<p>Expected at <span class="mono">' + esc(S.status.path) + "</span>.</p></div>";
    renderSheet();
    return;
  }
  let html = "";
  if (S.error) html += '<div class="callout err">' + esc(S.error) + "</div>";
  const views = { find: viewFind, upgrades: viewUpgrades, mail: viewSettings };
  html += (views[S.tab] || viewFind)();
  app.innerHTML = html;
  renderSheet();
  if (S.tab === "find") requestAnimationFrame(scrollChat);
}

function renderTabbar() {
  const bar = $("tabbar");
  bar.innerHTML = TABS.map(([id, label, icon]) =>
    '<button class="' + (S.tab === id ? "on" : "") + '" data-act="tab" data-tab="' + id + '" aria-label="' + label + '">' +
    '<svg viewBox="0 0 20 20">' + icon + "</svg><span>" + label + "</span></button>").join("");
}

function setTab(tab) {
  S.tab = tab;
  if (tab === "mail" && !S.mail.loaded && !S.mail.loading) loadMail();
  if (tab === "find" && S.offer) { loadCompanies(); loadFindStates(); }
  render();
  window.scrollTo({ top: 0, behavior: "smooth" });
}

function pageHead(title, sub) {
  return '<div class="page-head"><div><h2>' + esc(title) + "</h2><p>" + esc(sub) + "</p></div></div>";
}

/* ------------------------------------------------------------- upgrades */
/* The owner's own affiliate shelf. Hard-coded on purpose: it survives the
   Lead Studio folder moving, a missing database or a wiped data folder.
   Copied from D:\LeadStudio_Personal\engine\upgrades.py. */
const UPGRADES = [
  { id: 1, name: "HYROS - ad tracking for paid social", category: "tracking", url: "http://hyros.com/affiliate-grow.html?fpr=juraj70", commission: "affiliate programme", keywords: "ecommerce, shopify, paid ads, meta ads, facebook ads, google ads, agency, roas, attribution", description: "Ad tracking that catches the sales Meta and Google miss, built for accounts spending $5K+/month on ads." },
  { id: 2, name: "HYROS AIR - AI sales agent", category: "tracking", url: "http://hyros.com/affiliate-grow.html?fpr=juraj70", commission: "affiliate programme", keywords: "sales, ai agent, follow up, ads, ecommerce, agency", description: "HYROS's AI sales agent that follows up with the leads your ads already generated." },
  { id: 3, name: "DataFast - revenue attribution", category: "analytics", url: "https://datafa.st/?via=juraj", commission: "affiliate programme", keywords: "ecommerce, saas, analytics, attribution, marketing, revenue, shopify", description: "Analytics that shows which marketing channels actually drive revenue, from first click to customer." },
  { id: 4, name: "PLAI - AI ads management", category: "ads", url: "https://app.plai.io/?rfsn=7874301.f07fd9", commission: "affiliate programme", keywords: "ads, google ads, facebook ads, ecommerce, agency, marketing, creative", description: "AI ads management: run Google and Facebook campaigns, find keywords and creative angles faster." },
  { id: 5, name: "BabyLoveGrowth - SEO and AI traffic", category: "seo", url: "https://babylovegrowth.ai/?via=juraj", commission: "affiliate programme", keywords: "seo, content, blog, backlinks, traffic, chatgpt, ecommerce, saas, agency", description: "Backlinks and SEO-optimised content that get Google and ChatGPT traffic without a content team." },
  { id: 6, name: "WhitePress - content marketing", category: "seo", url: "https://www.whitepress.com/d84ve", commission: "affiliate programme", keywords: "seo, content, articles, publishing, pr, marketing, agency", description: "Content marketing platform for publishing articles and sponsored content across thousands of sites." },
  { id: 7, name: "PinGenerator - Pinterest pins", category: "social", url: "https://pingenerator.com/?pgref=brando", commission: "affiliate programme", keywords: "pinterest, ecommerce, blog, affiliate, social media, traffic, shopify", description: "Generates Pinterest pins for ecommerce stores, blogs and affiliate sites at volume." },
  { id: 8, name: "bundle.social - unified social API", category: "social", url: "https://bundle.social", commission: "affiliate programme", keywords: "social media, api, developer, automation, scheduling, agency, saas", description: "One API for posting to every social network, built for developers and agencies shipping automation." },
  { id: 9, name: "micro1 - license your operational data", category: "ai", url: "https://company.micro1.ai/register/?referralCode=7a3a6a29-09f7-4c7a-8d43-1a2a789d8374&utm_source=referral&utm_medium=share&utm_campaign=job_referral", commission: "referral programme", keywords: "ai, data, enterprise, operations, 30 employees, manufacturing, logistics, saas", description: "Get paid to license your company's operational data - aimed at firms with 30+ employees." },
  { id: 10, name: "Red Points - brand protection", category: "brand", url: "https://www.redpoints.com/request-demo-affiliate/?referredid=255256383275", commission: "affiliate programme", keywords: "brand, counterfeit, impersonation, ecommerce, trademark, fraud, marketplace, fashion", description: "Detects and removes counterfeits and brand impersonators across marketplaces, social and websites." },
  { id: 11, name: "QuoteIQ - software for home service pros", category: "home services", url: "https://admin-quoteiq.web.app/register?via=juraj", commission: "affiliate programme", keywords: "roofing, plumbing, hvac, landscaping, construction, contractor, estimates, invoices, crm", description: "All-in-one CRM for home service contractors: estimates, invoices, scheduling and customers." },
  { id: 12, name: "Ataraxis - virtual assistants", category: "staffing", url: "https://ataraxismgmt.com/hire-virtual-assistants/?fpr=juraj-6235be", commission: "affiliate programme", keywords: "virtual assistant, staffing, outsourcing, hiring, agency, ecommerce, real estate, admin", description: "Hire vetted virtual assistants from the Philippines, Latin America and South Africa in under two weeks." },
  { id: 13, name: "Dermis - clinic sales engine", category: "medical", url: "https://www.dermis.app/?_from=juraj36", commission: "affiliate programme", keywords: "clinic, medical, dental, medspa, aesthetics, dermatology, patients, booking, healthcare", description: "A 24/7 sales engine for clinics: captures and converts patient enquiries automatically." },
  { id: 14, name: "Synder - accounting for ecommerce", category: "accounting", url: "https://partnerstack.synder.com/pivopolitickeinovacieveselychobcanov6926", commission: "affiliate programme", keywords: "accounting, bookkeeping, ecommerce, saas, shopify, quickbooks, xero, reconciliation, finance", description: "AI-driven accounting infrastructure that syncs ecommerce and SaaS revenue into QuickBooks or Xero." },
  { id: 15, name: "Lumrid - bulk email verifier", category: "outreach", url: "http://lumrid.com", commission: "affiliate programme", keywords: "email verification, deliverability, cold email, lists, bounces, outreach", description: "Unlimited bulk email verification to clean a list before you spend sends on it." },
  { id: 16, name: "ManyReach - cold email sending", category: "outreach", url: "https://go.manyreach.com/?prtnr=juraj", commission: "affiliate programme", keywords: "cold email, outreach, sending, deliverability, agency, sales, leads", description: "Cold email platform with warmed mailboxes and 300,000 emails a month, for life." },
  { id: 17, name: "Smartlead - cold email at scale", category: "outreach", url: "https://smartlead.ai/?via=juraj", commission: "affiliate programme", keywords: "cold email, outreach, agency, sales, campaigns, deliverability, leads", description: "Cold email software for sales teams running outbound at scale, with mailbox rotation." },
  { id: 18, name: "GoHighLevel - agency CRM", category: "crm", url: "https://www.gohighlevel.com/?fp_ref=brando-gives10", commission: "affiliate programme", keywords: "agency, crm, funnels, automation, white label, sms, marketing, local business", description: "All-in-one sales and marketing platform agencies can white-label and resell to clients." },
  { id: 19, name: "Keap - small business CRM", category: "crm", url: "https://get.keap.com/x998m0310xtl", commission: "affiliate programme", keywords: "crm, small business, automation, email marketing, local business, service business", description: "CRM and marketing automation built for small businesses that run on referrals and follow-up." },
  { id: 20, name: "Flowlu - projects and CRM", category: "crm", url: "https://www.flowlu.com/?fpr=juraj-4ffd03", commission: "affiliate programme", keywords: "crm, project management, agency, tasks, invoicing, small business, operations", description: "Project management and CRM in one: tasks, deals, invoices and client portals." },
  { id: 22, name: "Sendr - cold outreach platform", category: "outreach", url: "https://sendr.cello.so/gbD8PgNDYQv", commission: "affiliate programme", keywords: "outreach, cold email, linkedin, campaigns, agency, sales, leads", description: "Outreach platform for running multi-channel prospecting campaigns from one place." },
  { id: 23, name: "Decodo - proxies and scraping", category: "data", url: "https://decodo.com/?utm_medium=affiliate&utm_source=Juraj+Brandobur&promoter_id=15856303&fpr=3637892", commission: "affiliate programme", keywords: "proxy, scraping, data, web data, automation, developer, ecommerce, price monitoring", description: "Residential, mobile, ISP and datacenter proxies plus a web data API for collecting public data at scale." },
  { id: 24, name: "Webglobe - hosting and domains", category: "infrastructure", url: "https://webglobe.sk/?dealer=266740", commission: "dealer programme", keywords: "hosting, domains, website, small business, slovakia, email, wordpress", description: "Web hosting and domain registration for small businesses, with local support." },
  { id: 25, name: "CommissionCrowd - commission-only sales", category: "sales", url: "https://www.commissioncrowd.com/?ref=jurajbrandobur3", commission: "referral programme", keywords: "sales, commission only, agents, b2b, partnerships, saas, distribution", description: "Marketplace of commission-only sales agents and reps for products looking for distribution." },
  { id: 26, name: "Ambassador - referral programmes", category: "referrals", url: "http://referral.getambassador.com/6msVFj", commission: "affiliate programme", keywords: "referral, affiliate, partnerships, ecommerce, saas, tracks, incentives, marketing", description: "Referral and partner programme software: cut acquisition costs and recover unused incentive budgets." },
  { id: 27, name: "Dealify - SaaS lifetime deals", category: "software deals", url: "https://dealify.com/?ref=juraj_brandobur", commission: "affiliate programme", keywords: "saas, lifetime deal, software, small business, founder, tools, budget", description: "Marketplace of SaaS lifetime deals for founders and small teams that want tools without subscriptions." },
  { id: 28, name: "Leadscm - 700M+ contact database", category: "data", url: "https://123brando--verkaufstunnel.thrivecart.com/leadscm-unlimited-leads-offer/", commission: "affiliate programme", keywords: "leads, database, b2b, email list, prospecting, sales, data", description: "Contact database with 700M+ leads and no export limits, aimed at outbound teams." },
  { id: 29, name: "Dropship.io - winning products", category: "ecommerce", url: "https://dropship.io/?fpr=juraj-13", commission: "affiliate programme", keywords: "dropshipping, ecommerce, product research, shopify, ads, store, trend", description: "Product research for dropshipping and ecommerce: find products already selling before you stock them." },
];

function viewUpgrades() {
  const cat = S.upg.cat;
  const cats = [];
  UPGRADES.forEach((o) => {
    const c = o.category || "other";
    if (!cats.includes(c)) cats.push(c);
  });
  cats.sort();
  const list = UPGRADES.filter((o) => !cat || (o.category || "other") === cat);
  let html = pageHead("Upgrades", "Your own affiliate tools and links. This shelf is read-only.");
  html += '<section class="card"><div class="card-head"><h2>Recommended tools</h2>' +
    '<span class="badge">' + num(UPGRADES.length) + "</span></div>" +
    '<p class="muted">Pick the ones you need and sign up directly with the provider. Some links are affiliate links: we may earn a commission at no extra cost to you. The app works without any of them.</p>' +
    '<div class="chips">' +
      '<button class="chip' + (!cat ? " on" : "") + '" data-act="upg-cat" data-cat="">all ' + num(UPGRADES.length) + "</button>" +
      cats.map((c) => '<button class="chip' + (cat === c ? " on" : "") + '" data-act="upg-cat" data-cat="' + esc(c) + '">' +
        esc(c) + " " + num(UPGRADES.filter((o) => (o.category || "other") === c).length) + "</button>").join("") +
    "</div></section>";
  html += '<div class="upg-grid">' + list.map((o) => {
    const host = String(o.url || "").replace(/^https?:\/\//, "").split("/")[0].replace(/^www\./, "") || "site";
    const words = String(o.keywords || "").split(",").map((w) => w.trim()).filter(Boolean).slice(0, 6);
    return '<section class="card upg-card"><div class="card-head"><div><h2>' + esc(o.name) + "</h2>" +
      '<div class="small">' + esc(o.category || "other") + "</div></div>" +
      (o.commission ? '<span class="badge">' + esc(o.commission) + "</span>" : "") + "</div>" +
      '<p class="muted">' + esc(o.description || "") + "</p>" +
      '<div class="chips">' + words.map((w) => '<span class="chip">' + esc(w) + "</span>").join("") + "</div>" +
      '<a class="btn primary wide" href="' + esc(o.url) + '" target="_blank" rel="noopener sponsored">Visit ' +
      esc(host) + " &rarr;</a></section>";
  }).join("") + "</div>";
  html += '<section class="card legal"><div class="card-head"><h2>Legal notice</h2></div>' +
    "<p><b>Affiliate disclosure.</b> Some links on this page are affiliate or referral links. If you sign up or buy through them, we may receive a commission or other compensation from the provider. This is a material connection between us and the provider, disclosed in line with applicable endorsement and consumer-protection rules, including the U.S. FTC Endorsement Guides (16 C.F.R. Part 255) and the EU Unfair Commercial Practices Directive (Directive 2005/29/EC, as amended). The commission is paid by the provider and is already included in the price you pay: it is at no additional cost to you, does not increase the price, and you pay the same amount as when buying directly.</p>" +
    "<p>We are not the provider, its agent or a party to your agreement with it. Each tool, its price, plan, terms, support and results are the provider's alone. Descriptions are our own short summary at the time of writing; check the provider's current pricing and terms before you buy. Nothing here is a guarantee of results or professional advice.</p>" +
    "<p>This app is an independent project. It is not affiliated with, endorsed by or sponsored by any provider listed on this page. All product names, logos and brands are the property of their respective owners.</p></section>";
  return html;
}

/* ---------------------------------------------------------------- find */
function viewFind() {
  let html = '<section class="card">' +
    '<div class="card-head"><span class="step">1</span><h2>What you sell</h2></div>' +
    '<p class="muted">Pick an offer. The table already scores which companies fit it.</p>' +
    '<div class="offers">' + S.offers.map((o) => {
      const on = S.offer === o.name;
      return '<button class="offer' + (on ? " on" : "") + '" data-act="offer" data-name="' + esc(o.name) + '">' +
        "<b>" + esc(shortName(o.name)) + "</b>" +
        "<span>" + (o.in_db ? num(o.qualified) + " fit" : "no rows yet") + "</span>" +
        "</button>";
    }).join("") + "</div>" +
    '<div class="or"><span>or read a website</span></div>' +
    '<div class="row"><select id="read-offer" aria-label="Offer for this site">' + offerOptions(S.readOffer || S.offer) + "</select></div>" +
    '<div class="row">' +
      '<input id="domain" type="text" inputmode="url" autocomplete="off" placeholder="yourcompany.com" value="' + esc(S.domain) + '">' +
      '<button class="btn" data-act="analyze"' + (S.busy ? " disabled" : "") + ">" +
        (S.busy ? "Reading..." : "Read the site") + "</button>" +
    "</div></section>";

  html += chatCard();

  if (S.offer) {
    const off = S.offers.find((o) => o.name === S.offer);
    const loaded = S.items.filter((it) => it.email).length;
    const hunting = S.hunt.busy || Boolean(S.hunt.job && (S.hunt.job.status === "running" || S.hunt.job.status === "stopping"));
    const running = S.busy || S.radarBusy || hunting;
    const validCount = validFoundCount();
    html += '<section class="card">' +
      '<div class="card-head"><span class="step">2</span><h2>' + esc(shortName(S.offer)) + "</h2>" +
      '<span class="badge">matched</span>' +
      '<button class="btn tiny" data-act="toggle-min" style="margin-left:auto">' +
        (S.min ? "Show results" : "Minimize") + "</button></div>" +
      (off && off.description ? '<p class="muted">' + esc(off.description) + "</p>" : "") +
      '<div class="row">' +
        '<select id="size" aria-label="Company size">' + sizeOptions(S.brief && S.brief.size) + "</select>" +
        '<input id="country" type="text" autocomplete="off" placeholder="Country (blank = worldwide)" value="' +
          esc((S.brief && S.brief.country) || "") + '">' +
      "</div>" +
      '<button class="btn primary wide" data-act="run-all"' + (running ? " disabled" : "") + ">" +
        (running ? "Working..." : "Find, scan and hunt") + "</button>" +
      '<button class="btn wide" data-act="verify-all"' + (loaded && !S.busy ? "" : " disabled") + ">" +
        "Verify emails (MX)</button>" +
      '<button class="btn wide" data-act="add-valid"' + (foundEmailCount() && !S.busy ? "" : " disabled") + ">" +
        "Add Valid to company list</button>" +
      '<div class="row" style="margin-top:8px">' +
        '<input id="outreach-count" inputmode="numeric" placeholder="How many" value="' +
          esc(String((S.mail.sending && S.mail.sending.batch_size) || 3)) + '">' +
        '<button class="btn" data-act="outreach-start"' +
          (running || S.outreach.busy ? " disabled" : "") + ">" +
          (S.outreach.busy ? "Writing &amp; sending..." : "Write &amp; send") + "</button>" +
      "</div>" +
      outreachPanel() +
      '<p class="small">' + num(loaded) + " loaded emails - " + num(validCount) + " verified valid - " +
        num(foundEmailCount()) + " ready to add</p>" +
      (S.searched ? '<p class="result-note">' + num(S.total) + " companies match</p>" : "") +
      '<div class="' + (S.min ? "hidden" : "") + '">' + radarPanel() + huntPanel() + "</div>" +
      "</section>";
  } else if (S.brief && (S.brief.keywords || []).length) {
    html += '<section class="card">' +
      '<div class="card-head"><span class="step">2</span><h2>Who needs it</h2></div>' +
      '<p class="muted">' + esc(S.brief.summary || "") + "</p>" +
      '<div class="chips">' + (S.brief.keywords || []).map((k) => '<span class="chip">' + esc(k) + "</span>").join("") + "</div>" +
      '<button class="btn primary wide" data-act="search"' + (S.busy ? " disabled" : "") + ">" +
        (S.busy ? "Searching..." : "Search the table") + "</button>" +
      (S.searched ? '<p class="result-note">' + num(S.total) + " companies match</p>" : "") +
      "</section>";
  }

  html += toolsPanel();
  if (S.offer) html += companiesPanel();
  if (S.searched && !S.min) html += findResults();
  return html;
}

const SIZE_BANDS = { "Small (1-50)": "small", "Mid (50-500)": "mid", "Large (500+)": "large" };
const SIZE_LABELS = { small: "Small (1-50)", mid: "Mid (50-500)", large: "Large (500+)" };

function activeFilterChips() {
  const f = S.radarFilters || {};
  const labels = { industry: "Industry", size: "Size", tech: "Technology", title: "Job position", country: "Country" };
  const parts = Object.keys(labels).filter((k) => f[k]).map((k) =>
    '<button class="chip on" data-act="radar-clear" data-kind="' + k + '">' +
      esc(labels[k]) + ": " + esc(k === "size" ? (SIZE_LABELS[f[k]] || f[k]) : f[k]) + " x</button>");
  if (!parts.length) return "";
  return '<div class="filter-bar">' + parts.join("") +
    '<button class="btn tiny" data-act="radar-clear" data-kind="all">Clear filters</button></div>';
}

function radarPanel() {
  const r = S.radar;
  if (S.radarError) return '<div class="panel"><p class="result-note" style="color:var(--red)">' + esc(S.radarError) + "</p></div>";
  if (!r) return "";
  const f = S.radarFilters || {};
  let html = '<div class="panel">' +
    '<div class="panel-head"><h3>' + esc(shortName(r.offer)) + ' - radar</h3><span class="badge">' + num(r.took_ms) + " ms</span></div>" +
    '<div class="tiles">' +
      '<div class="tile teal"><b>' + num(r.total) + '</b><span>companies</span></div>' +
      '<div class="tile amber"><b>' + (r.avg_rank || 0) + '</b><span>average fit</span></div>' +
      '<div class="tile"><b>' + num(r.with_email) + '</b><span>with an email</span></div>' +
      '<div class="tile"><b>' + (r.email_share || 0) + '%</b><span>email coverage</span></div>' +
    "</div>" +
    activeFilterChips() +
    '<p class="small">Click any bar or chip to filter the Companies list. Click it again to clear it.</p>';
  if ((r.industries || []).length) {
    html += '<div class="panel-head" style="margin-top:10px"><h3>Industries</h3></div>' +
      bars(r.industries, "count", null, (row) => num(row.count) + " - fit " + (row.avg_rank || 0), "industry", f.industry);
  }
  if ((r.sizes || []).length) {
    html += '<div class="panel-head" style="margin-top:10px"><h3>Company size</h3></div>' +
      bars(r.sizes, "count", null, (row) => num(row.count), "size", SIZE_LABELS[f.size] || "");
  }
  if ((r.technologies || []).length) {
    html += '<div class="panel-head" style="margin-top:10px"><h3>What their sites run</h3></div>' +
      '<div class="chips">' + r.technologies.map((t) =>
        '<button class="chip' + (String(f.tech).toLowerCase() === String(t.name).toLowerCase() ? " on" : "") +
        '" data-act="radar-filter" data-kind="tech" data-value="' + esc(t.name) + '">' +
        esc(t.name) + " - " + num(t.count) + "</button>").join("") + "</div>";
  }
  if ((r.titles || []).length) {
    html += '<div class="panel-head" style="margin-top:10px"><h3>Job positions</h3></div>' +
      bars(r.titles, "count", null, (row) => num(row.count), "title", f.title);
  }
  if ((r.countries || []).length) {
    html += '<div class="panel-head" style="margin-top:10px"><h3>Countries</h3></div>' +
      bars(r.countries, "count", null, (row) => num(row.count), "country", f.country);
  }
  return html + "</div>";
}

function huntPanel() {
  const j = S.hunt.job;
  if (S.hunt.error) return '<div class="panel"><p class="result-note" style="color:var(--red)">' + esc(S.hunt.error) + "</p></div>";
  if (!j) return "";
  const checked = Number(j.checked || 0);
  const total = Number(j.total || 0);
  const pct = total ? Math.min(100, Math.round(checked / total * 100)) : 0;
  const validCount = Number(j.valid_found || 0);
  const finished = j.status === "stopped" || j.status === "done";
  let html = '<div class="panel">' +
    '<div class="panel-head"><h3>Hunt - ' + esc(shortName(j.offer || S.offer)) + '</h3><span class="badge">' + esc(j.status || "") + "</span></div>" +
    '<div class="progress"><span style="width:' + pct + '%"></span></div>' +
    '<div class="hunt-meta"><span>' + checked + " / " + total + ' read</span><span>' + num(j.found || 0) + " emails found - " + num(validCount) + " valid</span></div>" +
    '<div class="hunt-actions">' +
      ((j.status === "running" || j.status === "stopping") ? '<button class="btn" data-act="hunt-stop"' + (j.status === "stopping" ? " disabled" : "") + ">Stop</button>" : "") +
      (finished && Number(j.found || 0) > 0 ? '<button class="btn primary" data-act="hunt-import">Add ' + num(j.found) + ' found emails to Companies</button>' : "") +
    "</div>" +
    (finished && Number(j.found || 0) > 0 ? '<p class="small">Stopped early is fine: everything found so far can still join the Companies list.</p>' : "") +
    (j.errors && j.errors.length ? '<p class="small">' + esc(j.errors[0]) + "</p>" : "") +
    "</div>";
  const items = j.items || [];
  if (items.length) {
    html += '<div class="results" style="margin-top:10px">' + items.map((it, i) => huntCard(it, i)).join("") + "</div>";
  }
  return html;
}

const FIND_STAGE_KEYS = {
  all: "all_rows", contacted: "contacted", unsubscribe: "unsubscribe",
  not_interested: "not_interested", positive: "positive", negative: "negative",
  referred: "referred",
};

function stageCount(id) {
  return Number((S.comp.counts || {})[FIND_STAGE_KEYS[id] || id] || 0);
}

function companiesPanel() {
  const c = S.comp;
  let html = '<section class="results">' +
    '<div class="results-head"><h2>Companies</h2><span class="muted">' +
      num(stageCount("all")) + " in this list" + (c.loading ? " - reading..." : "") + "</span></div>" +
    '<div class="seg">' + FIND_STAGES.map(([id, label]) =>
      '<button class="' + (c.stage === id ? "on" : "") + '" data-act="company-stage" data-stage="' + id + '">' +
        label + '<span class="n">' + num(stageCount(id)) + "</span></button>").join("") + "</div>" +
    activeFilterChips() +
    '<div class="results-tools">' +
      '<button class="btn tiny" data-act="replies-check">Check replies</button>' +
      '<button class="btn tiny" data-act="enrich"' + (S.enrichBusy ? " disabled" : "") + ">" +
        (S.enrichBusy ? "Enriching..." : "Enrich list") + "</button>" +
      '<button class="btn tiny" data-act="enrich-deep"' + (S.enrichBusy ? " disabled" : "") + ">" +
        (S.enrichBusy ? "Working..." : "Enrich + read sites") + "</button>" +
      '<button class="btn tiny" data-act="warc-enrich"' + (S.warc.busy ? " disabled" : "") +
        ' title="For contacts missing an email or a technology list: search the Common Crawl index, then read the archived page.">' +
        (S.warc.busy ? "Crawling " + num(S.warc.job ? S.warc.job.checked : 0) + "/" +
          num(S.warc.job ? S.warc.job.total : 0) + "..." : "Fill from Common Crawl") + "</button>" +
      (S.warc.busy ? '<button class="btn tiny" data-act="warc-stop">Stop</button>' : "") +
      sourceLine() +
    "</div>";
  if (c.error) return html + '<div class="callout err">' + esc(c.error) + "</div></section>";
  if (c.loading && !c.rows.length) {
    return html + '<div class="loading"><span class="spin"></span>Reading your companies...</div></section>';
  }
  if (!c.rows.length) {
    const msg = c.stage === "all"
      ? "No companies in this list yet. Run Find, scan and hunt, verify the emails and add the valid ones."
      : "Nothing in this stage yet. Replies appear here after the inbox is checked.";
    return html + '<div class="empty">' + msg + "</div></section>";
  }
  html += c.rows.map((row, i) => companyCard(row, i)).join("");
  if (stageCount(c.stage) > c.rows.length) {
    html += '<p class="small">Showing the first ' + c.rows.length + " of " + num(stageCount(c.stage)) + ".</p>";
  }
  return html + "</section>";
}

function baseName(path) {
  return String(path || "").split(/[\\/]/).pop() || "";
}

function sourceLine() {
  const offerId = offerIdOf(S.offer);
  const hit = (S.sources || []).find((s) =>
    Number(s.offer_id) === Number(offerId) && /[\\/]live[\\/]/i.test(s.path || ""));
  if (!hit) return "";
  return '<span class="muted mono">' + esc(baseName(hit.path)) + " - " + num(hit.rows) + " rows</span>";
}

function companyCard(c, i) {
  const meta = [c.signal, c.industry, sizeLabel(c.size), c.country, c.city]
    .filter(Boolean).map((v) => '<span class="chip">' + esc(v) + "</span>").join("");
  return '<article class="lead" style="--i:' + Math.min(i, 8) + '">' +
    '<div class="lead-top">' +
      (c.score ? '<span class="rank">' + esc(c.score) + "</span>" : "") +
      "<div><h3>" + esc(c.company || c.domain || c.email) + "</h3>" +
        (c.domain ? '<a href="https://' + esc(c.domain) + '" target="_blank" rel="noopener">' + esc(c.domain) + "</a>" : "") +
      "</div>" +
      '<span class="tag ' + esc(c.stage || "") + '">' + esc(c.stage || "") + "</span>" +
    "</div>" +
    '<div class="contact">' +
      "<b>" + esc(c.person || "no named contact") + "</b>" +
      (c.title ? "<span>" + esc(c.title) + "</span>" : "") +
      (c.email ? '<a class="mail" href="mailto:' + esc(c.email) + '">' + esc(c.email) + "</a>"
        : '<span class="no-mail">no email</span>') +
      verifyBadge(c) +
    "</div>" +
    replyBlock(c) +
    (meta ? '<div class="chips">' + meta + "</div>" : "") +
    (c.signal && c.reason ? '<p class="small why">' + esc(c.reason) + "</p>" : "") +
    '<div class="lead-actions">' +
      '<button class="btn tiny" data-act="pipe-open" data-id="' + c.id + '">Contact</button>' +
    "</div>" +
    "</article>";
}

function findResults() {
  let html = '<section class="results">' +
    '<div class="results-head"><h2>Matches</h2><span class="muted">' +
      num(S.total) + " match - showing " + S.items.length + " - " + num(S.took) + " ms</span></div>";
  if (!S.items.length) {
    html += '<div class="empty">No company matched. Widen the filters and try again.</div>';
  } else {
    html += S.items.map((it, i) => leadCard(it, i)).join("");
    if (S.offset + S.items.length < S.total) {
      html += '<button class="btn more" data-act="more"' + (S.busy ? " disabled" : "") + ">" +
        (S.busy ? "Loading..." : "More companies") + "</button>";
    }
  }
  return html + "</section>";
}

const REPLY_LABELS = {
  unsubscribe: "Unsubscribe", not_interested: "Not interested",
  positive: "Positive reply", negative: "Negative reply",
  referral: "Referred", "": "Reply",
};

function replyBlock(it) {
  const st = ("reply_text" in (it || {}))
    ? it
    : S.findStates[String(it.email || "").toLowerCase()];
  if (!st) return "";
  const when = Number(st.reply_ts || 0) > 0
    ? " - " + new Date(Number(st.reply_ts) * 1000).toLocaleDateString() : "";
  if (st.reply_text) {
    return '<div class="reply"><b>' + esc(REPLY_LABELS[st.reply_kind] || "Reply") + when + "</b>" +
      "<p>" + esc(String(st.reply_text).slice(0, 400)) + "</p></div>";
  }
  if (Number(st.sent_ts || 0) > 0 || st.stage === "engaged") {
    return '<div class="reply sent"><b>Contacted' + when + "</b><p>Email sent - waiting for a reply.</p></div>";
  }
  return "";
}

function leadCard(it, i) {
  const meta = [it.industry, sizeLabel(it.company_size), it.country, it.city]
    .filter(Boolean).map((v) => '<span class="chip">' + esc(v) + "</span>").join("");
  return '<article class="lead" style="--i:' + Math.min(i, 8) + '">' +
    '<div class="lead-top">' +
      (it.rank ? '<span class="rank">' + esc(it.rank) + "</span>" : "") +
      "<div><h3>" + esc(it.company || it.domain) + "</h3>" +
      '<a href="' + esc(it.website || ("https://" + it.domain)) + '" target="_blank" rel="noopener">' +
        esc(it.domain) + "</a></div>" +
    "</div>" +
    '<div class="contact">' +
      "<b>" + esc(it.contact || "no named contact") + "</b>" +
      (it.title ? "<span>" + esc(it.title) + "</span>" : "") +
      (it.email
        ? '<a class="mail" href="mailto:' + esc(it.email) + '">' + esc(it.email) + "</a>"
        : '<span class="no-mail">no email</span>') +
      verifyBadge(it) +
    "</div>" +
    replyBlock(it) +
    (meta ? '<div class="chips">' + meta + "</div>" : "") +
    (it.why ? '<p class="why">' + esc(it.why) + "</p>" : "") +
    '<div class="lead-actions">' +
      '<button class="btn tiny" data-act="write-item" data-i="' + i + '">Contact</button>' +
    "</div>" +
    "</article>";
}

/* ---------------------------------------------------------------- chat */
function chatCard() {
  const c = S.chat;
  const off = c.configured === false || c.failed || c.offline;
  let log = "";
  if (!c.messages.length) {
    log = '<div class="msg note">I can search the 3.9M table, hunt and verify emails, read the inbox, qualify, write and send. Ask in plain language.</div>';
  } else {
    log = c.messages.map((m) => '<div class="msg ' + (m.role === "user" ? "user" : "assistant") + '">' +
      esc(m.content) + "</div>").join("");
  }
  if (c.busy) log += '<div class="msg assistant typing">Working...</div>';
  const suggests = c.messages.length < 2 ? [
    "Find 20 QuoteIQ in United States", "Hunt 25 micro1", "Radar Dermis",
    "Read the inbox", "Show my stats",
  ].map((t) => '<button class="suggest" data-act="chat-suggest" data-text="' + esc(t) + '">' + esc(t) + "</button>").join("") : "";
  return '<section class="card chat-card">' +
    '<div class="chat-head"><span class="chat-dot' + (off ? " off" : "") + '"></span><h2>Operator</h2>' +
      '<span class="chat-model">' + esc(off ? "local commands" : (c.provider || "LLM")) + "</span></div>" +
    '<p class="muted">One chat drives the whole flow: find, qualify, write, read and send.</p>' +
    '<div class="chat-log" id="chat-log">' + log + "</div>" +
    (suggests ? '<div class="suggests">' + suggests + "</div>" : "") +
    '<div class="chat-input">' +
      '<input id="chat-text" type="text" autocomplete="off" placeholder="Ask the operator..."' + (c.busy ? " disabled" : "") + ">" +
      '<button class="btn primary" data-act="chat-send"' + (c.busy ? " disabled" : "") + ">Send</button>" +
    "</div>" +
    "</section>";
}

function scrollChat() {
  const el = $("chat-log");
  if (el) el.scrollTop = el.scrollHeight;
}

function chatContext() {
  return {
    tab: S.tab,
    offer: S.offer || "",
    offer_id: offerIdOf(S.offer),
    size: (S.brief && S.brief.size) || "",
    country: (S.brief && S.brief.country) || "",
    hunt_job: S.hunt.jobId || "",
    items: S.items.slice(0, 40).map((it) => ({
      company: it.company, domain: it.domain, email: it.email, contact: it.contact,
      title: it.title, industry: it.industry, company_size: it.company_size,
      country: it.country, city: it.city, why: it.why, rank: it.rank,
      verify_status: it.verify_status,
    })),
  };
}

async function sendChat(text) {
  text = String(text || "").trim();
  if (!text || S.chat.busy) return;
  S.chat.messages.push({ role: "user", content: text });
  S.chat.busy = true;
  S.tab = "find";
  render();
  try {
    const history = S.chat.messages.slice(-9, -1).map((m) => ({ role: m.role, content: m.content }));
    const data = await post("/api/chat", { message: text, history, context: chatContext() });
    S.chat.messages.push({ role: "assistant", content: data.answer || "(no answer)" });
    if (data.offline) S.chat.offline = true;
    applyUi(data.ui);
  } catch (e) {
    S.chat.failed = true;
    S.chat.messages.push({
      role: "assistant",
      content: "Chat error: " + e.message + "\n\nThe LLM provider may be out of credits. Local commands still work: try \"find 20 QuoteIQ in United States\", \"hunt 10 micro1\", \"radar Dermis\" or \"stats\".",
    });
  } finally {
    S.chat.busy = false;
    render();
  }
}

function applyUi(ui) {
  if (!ui) return;
  if (ui.offer) {
    S.offer = ui.offer;
    S.brief = Object.assign({}, S.brief || {}, { offer: ui.offer });
    if (ui.size != null) S.brief.size = ui.size;
    if (ui.country != null) S.brief.country = ui.country;
    localStorage.setItem("ls_offer", ui.offer);
    S.radarOffer = ui.offer;
    S.hunt.offer = ui.offer;
  }
  if (ui.domain) S.domain = ui.domain;
  if (ui.brief) S.brief = ui.brief;
  if (ui.items) {
    S.items = ui.items || [];
    S.total = ui.total || S.items.length;
    S.took = ui.took || 0;
    S.offset = 0;
    S.searched = true;
    S.tab = "find";
  }
  if (ui.verified) {
    const by = new Map((ui.verified || []).map((v) => [String(v.email || "").toLowerCase(), v]));
    S.items = S.items.map((it) => {
      const hit = by.get(String(it.email || "").toLowerCase());
      return hit ? Object.assign({}, it, { verify_status: hit.status, verify_detail: hit.detail }) : it;
    });
  }
  if (ui.radar) { S.radar = ui.radar; S.radarOffer = ui.offer || S.radarOffer; S.tab = "find"; }
  if (ui.mailboxes) { S.mail.boxes = ui.mailboxes; S.mail.loaded = true; S.tab = "mail"; }
  if (ui.inbox) { S.mail.inbox = ui.inbox; S.tab = "mail"; }
  if (ui.hunt_job) {
    S.hunt.jobId = ui.hunt_job;
    S.hunt.offer = ui.offer || S.hunt.offer;
    S.tab = "find";
    startHuntPolling();
  }
  if (ui.write) {
    const angle = ui.write.angle || "Pain";
    S.writer = {
      item: { company: "Email draft" }, offer: ui.write.offer || S.offer,
      examples: { [angle]: ui.write }, angle,
      subject: ui.write.subject || "", body: ui.write.body || "",
    };
    S.tab = "find";
  }
  if (ui.tab && !ui.items && !ui.radar && !ui.hunt_job && !ui.mailboxes && !ui.inbox) {
    const tab = (ui.tab === "radar" || ui.tab === "hunt" || ui.tab === "write" ||
      ui.tab === "pipeline" || ui.tab === "refer") ? "find" : ui.tab;
    S.tab = tab;
  }
}

/* ---------------------------------------------------------------- radar */
function bars(rows, key, max, formatter, kind, active) {
  const top = max || Math.max(1, ...rows.map((r) => Number(r[key] || 0)));
  return '<div class="bars">' + rows.map((r) => {
    const v = Number(r[key] || 0);
    const on = active && String(active).toLowerCase() === String(r.name).toLowerCase();
    const attr = kind ? ' data-act="radar-filter" data-kind="' + kind + '" data-value="' + esc(r.name) + '"' : "";
    const tag = kind ? "button" : "div";
    return "<" + tag + ' class="bar-row' + (on ? " on" : "") + '"' + attr + ">" +
      '<span class="bar-label">' + esc(r.name) + "</span>" +
      '<span class="bar-value">' + (formatter ? formatter(r) : num(v)) + "</span>" +
      '<div class="bar-track"><div class="bar-fill" style="width:' + Math.max(2, Math.round(v / top * 100)) + '%"></div></div></' + tag + ">";
  }).join("") + "</div>";
}

async function scanRadar() {
  if (!S.offer) return toast("Pick an offer first.", true);
  if ($("size")) S.brief = Object.assign({}, S.brief || {}, { offer: S.offer, size: val("size"), country: val("country") });
  S.radarOffer = S.offer;
  S.radarSize = S.brief.size;
  S.radarCountry = S.brief.country;
  S.radarBusy = true;
  S.radarError = "";
  render();
  try {
    const qs = new URLSearchParams({ offer: S.offer, size: S.brief.size, country: S.brief.country });
    S.radar = await api("/api/radar?" + qs.toString());
  } catch (e) {
    S.radarError = e.message;
  } finally {
    S.radarBusy = false;
    render();
  }
}

/* ---------------------------------------------------------------- hunt */
function huntCard(it, i) {
  const meta = [it.industry, sizeLabel(it.company_size), it.country, it.city]
    .filter(Boolean).map((v) => '<span class="chip">' + esc(v) + "</span>").join("");
  return '<article class="lead" style="--i:' + Math.min(i, 8) + '">' +
    '<div class="lead-top">' +
      (it.rank ? '<span class="rank">' + esc(it.rank) + "</span>" : "") +
      "<div><h3>" + esc(it.company || it.domain) + "</h3>" +
      '<a href="https://' + esc(it.domain) + '" target="_blank" rel="noopener">' + esc(it.domain) + "</a></div>" +
    "</div>" +
    '<div class="contact">' +
      (it.email ? '<a class="mail" href="mailto:' + esc(it.email) + '">' + esc(it.email) + "</a>" : '<span class="no-mail">no email on the site</span>') +
      verifyBadge(it) +
    "</div>" +
    (meta ? '<div class="chips">' + meta + "</div>" : "") +
    '<p class="why">' + esc(it.why || "") + "</p>" +
    "</article>";
}

function foundWithEmail() {
  const map = new Map();
  const hunt = (S.hunt.job && S.hunt.job.items) || [];
  for (const it of hunt.concat(S.items)) {
    const email = String(it.email || "").trim().toLowerCase();
    if (email) map.set(email, it);
  }
  return Array.from(map.values());
}

function validFoundCount() {
  const huntValid = Number((S.hunt.job && S.hunt.job.valid_found) || 0);
  const searchValid = S.items.filter((it) => it.verify_status === "valid").length;
  return huntValid + searchValid;
}

function foundEmailCount() {
  const huntFound = Number((S.hunt.job && S.hunt.job.found) || 0);
  const searchFound = S.items.filter((it) => String(it.email || "").trim()).length;
  return Math.max(huntFound, 0) + searchFound;
}

function radarFilter(kind, value) {
  const f = S.radarFilters || (S.radarFilters = {});
  const clean = kind === "size" ? (SIZE_BANDS[value] || value || "") : String(value || "");
  const same = String(f[kind] || "").toLowerCase() === String(clean).toLowerCase();
  f[kind] = same ? "" : clean;
  loadCompanies();
  render();
}

function clearRadarFilter(kind) {
  const f = S.radarFilters || (S.radarFilters = {});
  if (kind === "all") Object.keys(f).forEach((key) => { f[key] = ""; });
  else f[kind] = "";
  loadCompanies();
  render();
}

async function loadFindStates() {
  const emails = S.items.map((it) => String(it.email || "").trim()).filter(Boolean);
  if (!S.offer || !emails.length) {
    S.findStates = {};
    return;
  }
  try {
    const data = await post("/api/find/reply_state", { offer: S.offer, emails });
    S.findStates = data.states || {};
  } catch (e) {
    S.findStates = {};
  }
}

async function loadCompanies(opts) {
  const quiet = Boolean(opts && opts.quiet);
  if (!S.offer) {
    S.comp.rows = [];
    S.comp.counts = {};
    return;
  }
  const offerId = offerIdOf(S.offer);
  S.comp.loading = true;
  if (!quiet && S.tab === "find") render();
  try {
    const qs = new URLSearchParams({ stage: S.comp.stage, limit: "300" });
    if (offerId) qs.set("offer_id", String(offerId));
    const f = S.radarFilters || {};
    ["industry", "size", "tech", "title", "country"].forEach((key) => { if (f[key]) qs.set(key, f[key]); });
    const data = await api("/api/candidates?" + qs.toString());
    S.comp.rows = data.candidates || [];
    S.comp.counts = data.counts || {};
    S.comp.loaded = true;
    S.comp.error = "";
  } catch (e) {
    S.comp.error = e.message;
  } finally {
    S.comp.loading = false;
    if (!quiet && S.tab === "find") render();
  }
  if (!quiet) maybeCheckReplies();
}

async function maybeCheckReplies() {
  if (S.checkingReplies) return;
  if (Date.now() - Number(S.lastReplyCheck || 0) < 10 * 60 * 1000) return;
  if (stageCount("contacted") <= 0) return;
  S.lastReplyCheck = Date.now();
  S.checkingReplies = true;
  try {
    const data = await post("/api/replies/check", { days: 7 });
    if (data.replied || data.bounced) {
      toast("Inbox: " + data.replied + " replies, " + data.bounced + " bounces");
      await loadCompanies({ quiet: true });
    }
  } catch (e) {
    /* a mailbox that is down must not block the list */
  } finally {
    S.checkingReplies = false;
  }
}

async function checkRepliesNow() {
  toast("Reading the inbox...");
  try {
    const data = await post("/api/replies/check", { days: 14 });
    toast("Replies: " + data.replied + ", bounces: " + data.bounced +
      (data.errors && data.errors.length ? " - " + data.errors[0] : ""));
    await loadCompanies();
  } catch (e) {
    toast(e.message, true);
  }
}

async function enrichCompanies(deep) {
  if (!S.offer) return toast("Pick an offer first.", true);
  if (S.enrichBusy) return;
  S.enrichBusy = true;
  render();
  try {
    const data = await post("/api/enrich", {
      offer: S.offer, limit: 120, deep: Boolean(deep), filters: S.radarFilters || {},
    });
    if (!data.ok) throw new Error(data.error || "Enrichment failed.");
    toast("Enriched " + data.checked + " - " + data.signals + " signals" +
      (deep ? " - " + data.sites + " sites read" : "") + ".");
    await loadCompanies({ quiet: true });
  } catch (e) {
    toast(e.message || "Enrichment failed.", true);
  } finally {
    S.enrichBusy = false;
    render();
  }
}

async function warcEnrich() {
  if (!S.offer) return toast("Pick an offer first.", true);
  if (S.warc.busy) return;
  S.warc.busy = true;
  S.warc.error = "";
  S.warc.job = null;
  render();
  try {
    const data = await post("/api/warc/enrich", { offer: S.offer, limit: 25, verify: true });
    S.warc.jobId = data.job_id;
    S.warc.job = { status: "running", stage: "starting", checked: 0, total: data.total,
      emails: 0, techs: 0, records: 0 };
    warcPolling();
  } catch (e) {
    S.warc.busy = false;
    toast(e.message || "Common Crawl enrichment failed.", true);
    render();
  }
}

function stopWarc() {
  if (!S.warc.jobId) return;
  post("/api/warc/stop", { id: S.warc.jobId })
    .then(() => toast("Stopping the Common Crawl run"))
    .catch((e) => toast(e.message, true));
}

function warcPolling() {
  clearTimeout(S.warc.timer);
  const tick = async () => {
    if (!S.warc.jobId) return;
    try {
      const data = await api("/api/warc/status?id=" + encodeURIComponent(S.warc.jobId));
      S.warc.job = data.job;
      S.warc.busy = Boolean(data.job && (data.job.status === "running" ||
        data.job.status === "stopping"));
      if (S.tab === "find") render();
      if (S.warc.busy) {
        S.warc.timer = setTimeout(tick, 2000);
        return;
      }
      const job = data.job || {};
      toast("Common Crawl: " + num(job.checked || 0) + " checked - " + num(job.emails || 0) +
        " emails, " + num(job.techs || 0) + " technology lists.");
      await loadCompanies({ quiet: true });
    } catch (e) {
      S.warc.error = e.message;
      S.warc.busy = false;
      if (S.tab === "find") render();
    }
  };
  S.warc.timer = setTimeout(tick, 1000);
}

function toolsPanel() {
  const t = S.rt;
  const k = t.keys || {};
  const keyLine = ["serper", "treg", "dnsniffer"].map((name) =>
    name + (k[name] ? " on" : " missing")).join(" - ");
  const shown = !!(t.dns || t.treg || t.osm);
  let html = '<details class="card radar"' + (shown || t.busy ? " open" : "") +
    '><summary>Radar - brands, maps and lists</summary>' +
    '<p class="small">' + esc(keyLine) + " - keys live in Settings.</p>";
  if (t.error) html += '<div class="callout err">' + esc(t.error) + "</div>";

  html += '<div class="rt-block"><h3>Brand watch</h3>' +
    '<p class="muted">Lookalike shops for the brands you protect. Free: it only asks DNS.</p>' +
    '<textarea id="brand-input" rows="2" placeholder="Nike, nike.com - one per line"></textarea>' +
    '<div class="row" style="margin-top:6px">' +
      '<button class="btn tiny" data-act="rt-add">Add brands</button>' +
      '<button class="btn tiny" data-act="rt-scan-all"' + (t.busy ? " disabled" : "") + ">" +
        (t.busy === "scan" ? "Scanning..." : "Scan all lookalikes") + "</button>" +
    "</div>" +
    '<div class="set-list" style="margin-top:8px">' + brandRows(t) + "</div>" +
    '<div class="row" style="margin-top:6px">' +
      '<input id="dork-brand" placeholder="Brand for a Google dork sweep">' +
      '<input id="dork-own" placeholder="Its domain (optional)">' +
    "</div>" +
    '<button class="btn tiny" data-act="rt-dorks" style="margin-top:6px"' + (t.busy ? " disabled" : "") + ">" +
      (t.busy === "dorks" ? "Sweeping..." : "Dork sweep (Serper)") + "</button>" +
    findingRows(t) +
    (t.findings.some((f) => f.has_mail) ?
      '<button class="btn tiny" data-act="rt-add-leads" style="margin-top:6px">Add mail-ready fakes to ' +
        esc(shortName(S.offer || "the list")) + "</button>" : "") +
    "</div>";

  html += '<div class="rt-block"><h3>OpenStreetMap</h3>' +
    '<p class="muted">Clinics for Dermis, trades for QuoteIQ. Free, no key.</p>' +
    '<input id="osm-text" placeholder="dentists in Bratislava" value="' + esc((t.osm && t.osm.label) || "") + '">' +
    '<div class="row" style="margin-top:6px">' +
      '<button class="btn tiny" data-act="osm-search"' + (t.busy ? " disabled" : "") + ">" +
        (t.busy === "osm" ? "Searching..." : "Search OSM") + "</button>" +
      '<button class="btn tiny" data-act="osm-import"' + (t.osm && t.osm.total && !t.busy ? "" : " disabled") + ">" +
        "Import to " + esc(shortName(S.offer || "offer")) + "</button>" +
    "</div>" +
    (t.osm && t.osm.ok ? '<p class="small">' + num(t.osm.total) + " found - " + num(t.osm.with_email) +
      " with an email, " + num(t.osm.website_only) + " with only a website - " + esc(t.osm.place || "") + "</p>" : "") +
    "</div>";

  html += '<div class="rt-block"><h3>Verify with Treg</h3>' +
    '<p class="muted">Paid per call, usually free on the public route. Paste one email per line.</p>' +
    '<textarea id="treg-emails" rows="2" placeholder="a@b.com, c@d.com"></textarea>' +
    '<div class="row" style="margin-top:6px">' +
      '<button class="btn tiny" data-act="treg-verify"' + (t.busy ? " disabled" : "") + ">" +
        (t.busy === "treg" ? "Checking..." : "Verify emails") + "</button>" +
      (t.treg && t.treg.valid ? '<button class="btn tiny" data-act="treg-add">Add ' +
        num(t.treg.valid) + " valid</button>" : "") +
    "</div>" + tregRows(t) + "</div>";

  html += '<div class="rt-block"><h3>Clean a domain list</h3>' +
    '<p class="muted">Drops names that cannot become a contact. DNSniffer needs the key; Common Crawl ' +
      'reads the Hugging Face host index, free and keyless.</p>' +
    '<p class="small"><a href="https://dnsniffer.com/monitor" target="_blank" rel="noopener">Monitor</a> - ' +
      '<a href="https://dnsniffer.com/typosquatting-checker" target="_blank" rel="noopener">Typosquatting checker</a> - ' +
      '<a href="https://dnsniffer.com/tools" target="_blank" rel="noopener">All tools</a></p>' +
    '<textarea id="dns-domains" rows="2" placeholder="one domain per line">' +
      esc(t.dnsInput || "") + "</textarea>" +
    '<div class="row" style="margin-top:6px">' +
      '<select id="dns-mode">' +
        '<option value="dnsniffer"' + ((t.dnsMode || "dnsniffer") === "dnsniffer" ? " selected" : "") + '>DNSniffer</option>' +
        '<option value="commoncrawl"' + (t.dnsMode === "commoncrawl" ? " selected" : "") + '>Common Crawl</option></select>' +
      '<button class="btn tiny" data-act="dns-check"' + (t.busy ? " disabled" : "") + ">" +
        (t.busy === "dns" ? "Checking..." : "Check") + "</button>" +
    "</div>" + dnsRows(t) + "</div>";
  return html + "</details>";
}

function brandRows(t) {
  if (!t.brands.length) return '<p class="small">No brands yet. Add one above.</p>';
  return t.brands.map((b) =>
    '<div class="rt-row"><span><b>' + esc(b.name) + "</b> " + esc(b.domain) + "</span>" +
      '<span class="small">' + num(b.findings) + " found - " + num(b.live) + " accept mail</span>" +
      '<button class="btn tiny" data-act="rt-scan" data-id="' + b.id + '"' + (t.busy ? " disabled" : "") + ">Scan</button>" +
      '<button class="btn tiny" data-act="rt-del" data-id="' + b.id + '">x</button></div>').join("");
}

function findingRows(t) {
  if (!t.findings.length) return "";
  return '<div class="set-list" style="margin-top:8px">' + t.findings.slice(0, 25).map((f) =>
    '<div class="rt-row"><span><b>' + esc(f.domain) + "</b> <span class=\"small\">" + esc(f.kind) +
      (f.has_mail ? " - accepts mail" : "") + "</span></span>" +
      '<span class="small">' + num(f.score) + "</span></div>").join("") + "</div>";
}

function tregRows(t) {
  const r = t.treg;
  if (!r || !r.rows || !r.rows.length) return "";
  return '<div class="set-list" style="margin-top:8px">' + r.rows.slice(0, 12).map((row) =>
    '<div class="rt-row"><span>' + esc(row.email) + "</span><span class=\"small\">" +
      esc(row.status) + "</span></div>").join("") + "</div>";
}

function dnsRows(t) {
  const r = t.dns;
  if (!r || !r.rows) return "";
  const rows = r.rows.slice(0, 8).map((row) =>
    '<div class="rt-row"><span>' + esc(row.domain) + "</span><span class=\"small\">" +
      esc(row.state) + (row.detail ? " - " + esc(row.detail) : "") + "</span></div>").join("");
  return '<p class="small">' + num(r.checked) + " checked - " + num(r.gone) + " would go: " +
    Object.keys(r.counts || {}).map((k) => k + " " + r.counts[k]).join(", ") +
    (r.crawl ? " - " + esc(r.crawl) : "") + "</p>" +
    (rows ? '<div class="set-list" style="margin-top:6px">' + rows + "</div>" : "");
}

async function loadTools(quiet) {
  try {
    const [brands, status] = await Promise.all([api("/api/brands"), api("/api/tools/status")]);
    S.rt.brands = brands.brands || [];
    S.rt.findings = brands.findings || [];
    S.rt.keys = { serper: status.serper, treg: status.treg, dnsniffer: status.dnsniffer };
    S.rt.loaded = true;
    if (!quiet) render();
  } catch (e) {
    S.rt.error = e.message;
  }
}

async function rtBusy(name, fn) {
  if (S.rt.busy) return;
  S.rt.busy = name;
  S.rt.error = "";
  render();
  try {
    await fn();
  } catch (e) {
    toast(e.message || "That did not work.", true);
    S.rt.error = e.message || "";
  } finally {
    S.rt.busy = "";
    render();
  }
}

function rtAdd() {
  const text = val("brand-input");
  if (!text) return toast("Type a brand and its domain.", true);
  return rtBusy("add", async () => {
    const data = await post("/api/brands/add", { text });
    toast("Brands added: " + (data.added || 0));
    await loadTools(true);
  });
}

function rtScan(id) {
  return rtBusy("scan", async () => {
    const data = await post("/api/brands/scan", id ? { id } : { all: true, limit: 50 });
    toast("Lookalikes: " + (data.findings || 0) + " found" +
      (data.checked ? " of " + data.checked + " names checked" : ""));
    await loadTools(true);
  });
}

function rtDorks() {
  const brand = val("dork-brand");
  if (!brand) return toast("Type the brand to sweep for.", true);
  const own = val("dork-own");
  return rtBusy("dorks", async () => {
    const data = await post("/api/brands/dorks", { brand, own: own ? [own] : [] });
    toast("Dork sweep: " + (data.hits || []).length + " domains from " + (data.queries || 0) + " queries");
    await loadTools(true);
  });
}

function rtDelete(id) {
  return rtBusy("del", async () => {
    await post("/api/brands/delete", { id });
    await loadTools(true);
  });
}

function rtAddLeads() {
  if (!S.offer) return toast("Pick an offer first.", true);
  const picks = S.rt.findings.filter((f) => f.has_mail);
  if (!picks.length) return toast("No finding accepts mail yet - scan a brand first.", true);
  return rtBusy("import", async () => {
    const items = picks.map((f) => ({ domain: f.domain, company: f.brand,
      why: f.reason || "lookalike of a protected brand", score: 70 }));
    const data = await post("/api/find/import", { offer: S.offer, items });
    toast("Added " + (data.added || 0) + " to " + shortName(S.offer));
    await loadCompanies({ quiet: true });
  });
}

function osmRun() {
  const text = val("osm-text");
  if (!text) return toast("Type what to look for and where.", true);
  return rtBusy("osm", async () => {
    S.rt.osm = await post("/api/osm/search", { text, limit: 200 });
    toast("OSM: " + num(S.rt.osm.total) + " businesses");
  });
}

function osmImport() {
  if (!S.offer) return toast("Pick an offer first.", true);
  const o = S.rt.osm;
  if (!o || !o.total) return toast("Run an OSM search first.", true);
  return rtBusy("osm-import", async () => {
    const data = await post("/api/osm/import", { offer: S.offer, category: o.category, area: o.area });
    toast("OSM added " + (data.added || 0) + " to " + shortName(S.offer));
    await loadCompanies({ quiet: true });
  });
}

function tregRun() {
  const raw = val("treg-emails");
  const emails = raw.split(/[\s,;]+/).filter(Boolean);
  if (!emails.length) return toast("Paste at least one email.", true);
  return rtBusy("treg", async () => {
    S.rt.treg = await post("/api/treg/verify", { emails });
    toast("Treg: " + S.rt.treg.valid + " valid of " + S.rt.treg.checked);
  });
}

function tregAdd() {
  if (!S.offer) return toast("Pick an offer first.", true);
  const rows = (S.rt.treg && S.rt.treg.rows || []).filter((r) => r.valid);
  if (!rows.length) return toast("Nothing valid to add.", true);
  return rtBusy("treg-add", async () => {
    const items = rows.map((r) => ({ email: r.email, why: "verified by Treg", score: 60 }));
    const data = await post("/api/find/import", { offer: S.offer, items });
    toast("Added " + (data.added || 0) + " verified emails");
    await loadCompanies({ quiet: true });
  });
}

function dnsRun() {
  const raw = val("dns-domains");
  const domains = raw.split(/[\s,;]+/).filter(Boolean);
  if (!domains.length) return toast("Paste at least one domain.", true);
  S.rt.dnsInput = raw;
  return rtBusy("dns", async () => {
    S.rt.dns = await post("/api/domains/check",
      { domains, mode: val("dns-mode") || S.rt.dnsMode || "dnsniffer" });
    toast("Checked " + S.rt.dns.checked + " - " + S.rt.dns.gone + " would go");
  });
}

async function loadSources() {
  try {
    const data = await api("/api/sources");
    S.sources = data.sources || [];
  } catch (e) {
    /* the list still works without the file list */
  }
}

async function syncSources() {
  toast("Re-reading the data files...");
  try {
    const data = await post("/api/sources/sync", { all: true });
    await loadSources();
    await loadCompanies();
    toast("Files read: " + (data.files || 0) + " files, " + (data.added || 0) +
      " new, " + (data.updated || 0) + " updated");
  } catch (e) {
    toast(e.message, true);
  }
}

async function syncFilesQuiet() {
  try {
    const data = await post("/api/sources/sync", { all: false });
    if ((data.added || 0) + (data.updated || 0) > 0) {
      await loadSources();
      if (S.offer) await loadCompanies({ quiet: true });
      toast("Files: " + (data.added || 0) + " new, " + (data.updated || 0) + " updated");
    }
  } catch (e) {
    /* a file that cannot be read must not stop the app */
  }
}

async function addValid() {
  if (!S.offer) return toast("Pick an offer first.", true);
  let added = 0, updated = 0, skipped = 0, total = 0;
  const statuses = {};
  try {
    const job = S.hunt.job;
    const jobId = (job && job.id) || S.hunt.jobId;
    if (jobId && Number((job && job.found) || 0) > 0) {
      const data = await post("/api/hunt/import", { job_id: jobId, offer: (job && job.offer) || S.offer });
      added += data.added || 0;
      skipped += data.skipped || 0;
      total += data.total || 0;
      Object.keys(data.statuses || {}).forEach((key) => {
        statuses[key] = (statuses[key] || 0) + data.statuses[key];
      });
    }
    const picks = S.items.filter((it) => String(it.email || "").trim() && it.verify_status !== "invalid");
    if (picks.length) {
      const data = await postImport(picks, S.offer);
      added += data.added || 0;
      updated += data.updated || 0;
      skipped += data.skipped || 0;
      total += data.total || 0;
      picks.forEach((it) => { it.added = true; });
    }
    if (!total) return toast("No found emails to add yet. Run Find, scan and hunt first.", true);
    await loadCompanies();
    await loadFindStates();
    await loadSources();
    toast(added + " leads added to the company list" +
      (updated ? ", " + updated + " updated" : "") +
      (skipped ? ", " + skipped + " already there" : "") +
      (statuses.valid ? " - " + statuses.valid + " valid" : ""));
  } catch (e) {
    toast(e.message, true);
  }
  render();
}

async function postImport(items, offer) {
  const list = (items || []).filter((it) => String(it.email || "").trim());
  let added = 0;
  let updated = 0;
  let skipped = 0;
  for (let i = 0; i < list.length; i += 400) {
    const data = await post("/api/find/import", { offer, items: list.slice(i, i + 400) });
    added += data.added || 0;
    updated += data.updated || 0;
    skipped += data.skipped || 0;
  }
  return { added, updated, skipped, total: list.length };
}

async function runAll() {
  if (!S.offer) return toast("Pick an offer first.", true);
  if (S.busy || S.radarBusy || S.hunt.busy) return;
  S.brief = Object.assign({}, S.brief || {}, { offer: S.offer, size: val("size"), country: val("country") });
  S.radar = null;
  S.hunt.job = null;
  S.hunt.jobId = "";
  S.hunt.error = "";
  await search(false);
  await scanRadar();
  await startHunt();
}

async function startHunt() {
  if (!S.offer) return toast("Pick an offer first.", true);
  S.hunt.offer = S.offer;
  S.hunt.size = (S.brief && S.brief.size) || "";
  S.hunt.country = (S.brief && S.brief.country) || "";
  S.hunt.limit = 0;
  S.hunt.busy = true;
  S.hunt.error = "";
  S.hunt.job = null;
  render();
  try {
    const data = await post("/api/hunt/start", {
      offer: S.hunt.offer, size: S.hunt.size, country: S.hunt.country, limit: S.hunt.limit,
    });
    S.hunt.jobId = data.job_id;
    S.hunt.job = { status: "running", stage: "starting", checked: 0, total: data.total, found: 0, items: [], offer: data.offer };
    startHuntPolling();
  } catch (e) {
    S.hunt.busy = false;
    S.hunt.error = e.message;
    render();
  }
}

function startHuntPolling() {
  clearTimeout(S.hunt.timer);
  const tick = async () => {
    if (!S.hunt.jobId) return;
    try {
      const data = await api("/api/hunt/status?job_id=" + encodeURIComponent(S.hunt.jobId));
      S.hunt.job = data.job;
      S.hunt.busy = Boolean(data.job && (data.job.status === "running" || data.job.status === "stopping"));
      if (S.tab === "find") render();
      if (S.hunt.busy) S.hunt.timer = setTimeout(tick, 1500);
    } catch (e) {
      S.hunt.error = e.message;
      S.hunt.busy = false;
      if (S.tab === "find") render();
    }
  };
  S.hunt.timer = setTimeout(tick, 800);
}

function outreachPanel() {
  const o = S.outreach;
  const j = o.job;
  if (o.error) {
    let err = '<div class="panel"><p class="result-note" style="color:var(--red)">' + esc(o.error) + "</p>";
    if (o.forceOffer) err += '<div class="hunt-actions"><button class="btn" data-act="outreach-force">Send anyway, outside the window</button></div>';
    return err + "</div>";
  }
  if (!j) return "";
  const running = j.status === "running" || j.status === "stopping";
  const done = Number(j.done || 0);
  const total = Number(j.limit || 0);
  const pct = total ? Math.min(100, Math.round(done / total * 100)) : 0;
  let html = '<div class="panel">' +
    '<div class="panel-head"><h3>Outreach - ' + esc(shortName(j.offer || S.offer)) + '</h3><span class="badge">' + esc(j.status || "") + "</span></div>" +
    '<div class="progress"><span style="width:' + pct + '%"></span></div>' +
    '<div class="hunt-meta"><span>' + done + " / " + total + ' drafted</span><span>' + num(j.sent || 0) + " sent - " + num(j.failed || 0) + " failed</span></div>" +
    (j.mailbox ? '<p class="small">From ' + esc(j.mailbox.from_email || j.mailbox.name || "mailbox") + (j.mailbox_note ? " - " + esc(j.mailbox_note) : "") + "</p>" : "") +
    (j.note ? '<p class="small">' + esc(j.note) + "</p>" : "") +
    (j.error ? '<p class="small" style="color:var(--red)">' + esc(j.error) + "</p>" : "") +
    (running ? '<div class="hunt-actions"><button class="btn" data-act="outreach-stop">Stop</button></div>' : "") +
    "</div>";
  const items = j.items || [];
  if (items.length) {
    html += '<div class="mail-list" style="margin-top:10px">' + items.map((it) =>
      '<div class="mail-item"><b>' + esc(it.company || it.email) + "</b>" +
      '<div class="subject">' + esc(it.subject || "(no subject)") + "</div>" +
      '<div class="from" style="' + (it.ok ? "color:var(--teal)" : "color:var(--red)") + '">' +
        esc(it.ok ? "sent to " + (it.email || "") : (it.email || "") + " - " + (it.error || "not sent")) + "</div></div>").join("") + "</div>";
  }
  return html;
}

async function startOutreach(force) {
  if (!S.offer) return toast("Pick an offer first.", true);
  if (S.outreach.busy) return;
  const offerId = offerIdOf(S.offer);
  const limit = Math.max(1, parseInt(val("outreach-count"), 10) || 1);
  S.outreach.busy = true;
  S.outreach.error = "";
  S.outreach.forceOffer = false;
  S.outreach.job = { status: "running", offer: S.offer, done: 0, limit: limit, sent: 0, failed: 0, items: [], note: "Drafting with the LLM..." };
  render();
  try {
    const data = await post("/api/outreach/run", { offer_id: offerId, limit: limit, force: Boolean(force) });
    S.outreach.jobId = data.job.id;
    S.outreach.job = data.job;
    startOutreachPolling();
  } catch (e) {
    S.outreach.busy = false;
    S.outreach.job = null;
    S.outreach.error = e.message;
    S.outreach.forceOffer = /window|force/i.test(e.message) && !force;
    render();
    if (!S.outreach.forceOffer) toast(e.message, true);
  }
}

function startOutreachPolling() {
  clearTimeout(S.outreach.timer);
  const tick = async () => {
    if (!S.outreach.jobId) return;
    try {
      const data = await api("/api/outreach/status?job_id=" + encodeURIComponent(S.outreach.jobId));
      S.outreach.job = data.job;
      const running = Boolean(data.job && (data.job.status === "running" || data.job.status === "stopping"));
      S.outreach.busy = running;
      if (S.tab === "find") render();
      if (running) {
        S.outreach.timer = setTimeout(tick, 1500);
      } else {
        loadCompanies();
        if (data.job && data.job.sent) toast(data.job.sent + " email" + (data.job.sent === 1 ? "" : "s") + " sent");
      }
    } catch (e) {
      S.outreach.error = e.message;
      S.outreach.busy = false;
      if (S.tab === "find") render();
    }
  };
  S.outreach.timer = setTimeout(tick, 900);
}

function stopOutreach() {
  if (!S.outreach.jobId) return;
  post("/api/outreach/stop", { job_id: S.outreach.jobId })
    .then(() => toast("Stopping the run"))
    .catch((e) => toast(e.message, true));
}

/* ---------------------------------------------------------------- mail */
function viewSettings() {
  const m = S.mail;
  const w = m.window || { open: false, note: "" };
  const send = m.sending || { window_start: 8, window_end: 18, weekdays_only: true, gap_seconds: 20, batch_size: 3 };
  let html = pageHead("Settings", "Mailboxes, LLM keys, email verifiers and offers");
  const phone = S.lan[0] || (location.origin.replace(/\/$/, "") + "/find/");
  html += '<section class="card"><div class="card-head"><h2>Use on your phone</h2>' +
    '<span class="badge">' + (S.canInstall ? "installable" : "browser") + "</span></div>" +
    '<p class="muted">Open this address on a phone on the same Wi-Fi and add it to the home screen. The computer stays on: the app reads its files and sends mail from here.</p>' +
    '<div class="form"><input readonly value="' + esc(phone) + '"></div>' +
    (S.canInstall ? '<button class="btn primary wide" data-act="install-app">Install app</button>' : "") +
    '<p class="small">On iPhone use Share &gt; Add to Home Screen. On Android use the browser menu &gt; Add to Home screen.</p></section>';
  html += '<section class="card"><div class="card-head"><h2>Sending settings</h2>' +
    '<span class="badge" style="' + (w.open ? "" : "color:var(--amber)") + '">' + (w.open ? "open" : "closed") + "</span></div>" +
    '<p class="muted">' + esc(w.note || "Sends only inside this window unless one run is forced.") + "</p>" +
    '<div class="fields">' +
      '<label class="field"><span>Sending starts at (hour 0-23)</span><input id="send-start" inputmode="numeric" placeholder="8" value="' + esc(String(send.window_start)) + '"></label>' +
      '<label class="field"><span>Sending stops at (hour 0-23)</span><input id="send-end" inputmode="numeric" placeholder="18" value="' + esc(String(send.window_end)) + '"></label>' +
      '<label class="field"><span>Pause between emails (seconds)</span><input id="send-gap" inputmode="numeric" placeholder="20" value="' + esc(String(send.gap_seconds)) + '"></label>' +
      '<label class="field"><span>How many emails one run sends</span><input id="send-batch" inputmode="numeric" placeholder="3" value="' + esc(String(send.batch_size)) + '"></label>' +
    "</div>" +
    '<label class="check"><input id="send-weekdays" type="checkbox"' + (send.weekdays_only ? " checked" : "") + "> Send only Monday to Friday</label>" +
    '<p class="small">Start and stop are your local hours. The pause keeps a mailbox from looking like a bulk sender. The last box is the size of one Write &amp; send run.</p>' +
    '<button class="btn primary wide" data-act="save-sending" style="margin-top:8px">Save sending settings</button></section>';
  html += '<section class="card"><div class="card-head"><h2>Tool keys</h2>' +
    '<span class="badge">' + [["serper", "Serper"], ["treg", "Treg"], ["dnsniffer", "DNSniffer"]]
      .filter((pair) => (m.keys || {})[pair[0]]).length + " set</span></div>" +
    '<p class="muted">Serper powers the Google dork sweep. Treg verifies emails and reads Google Maps. DNSniffer checks whether a domain still exists.</p>' +
    '<div class="form">' +
      '<input id="key-serper" placeholder="Serper API key">' +
      '<input id="key-treg" placeholder="Treg team token">' +
      '<input id="key-dnsniffer" placeholder="DNSniffer API key">' +
    "</div>" +
    '<button class="btn primary wide" data-act="save-keys">Save keys</button>' +
    '<p class="small">Leave a box empty to keep the key that is already saved. Keys stay in data/settings.json on this computer.</p></section>';
  if (m.error) html += '<div class="callout err">' + esc(m.error) + "</div>";
  if (m.notice) html += '<div class="callout">' + esc(m.notice) + "</div>";
  html += '<section class="card"><div class="card-head"><h2>Mailboxes</h2>' +
    '<span class="badge">' + num((m.boxes || []).length) + "</span></div>" +
    '<div class="set-list">' + mailboxRows() + "</div>" +
    '<button class="btn wide" data-act="import-mailboxes" style="margin-top:8px">Import mailboxes from Lead Studio</button>' +
    '<p class="small">Copies every address and its password into this app, encrypted on this computer. After the import the Lead Studio folder can move and mail keeps working.</p>' +
    '<details class="adder"><summary>Add a mailbox</summary><div class="form">' +
      '<input id="mb-name" placeholder="Label (optional)">' +
      '<input id="mb-from-name" placeholder="From name">' +
      '<input id="mb-email" type="email" placeholder="From address">' +
      '<input id="mb-host" placeholder="SMTP host">' +
      '<input id="mb-port" inputmode="numeric" placeholder="Port (587)">' +
      '<input id="mb-user" placeholder="SMTP user (default: the address)">' +
      '<input id="mb-pass" type="password" placeholder="App password">' +
      '<input id="mb-limit" inputmode="numeric" placeholder="Daily limit (50)">' +
    '</div><button class="btn primary wide" data-act="set-add" data-kind="mailbox">Add mailbox</button></details></section>';
  html += '<section class="card"><div class="card-head"><h2>Mailboxes by domain</h2>' +
    '<span class="badge">' + num((m.domainRules || []).length) + "</span></div>" +
    '<p class="muted">Every inbox on a domain goes to one offer. That covers all the addresses at once, including ones added later. A single mailbox can still be changed by hand above.</p>' +
    '<div class="set-list">' + domainRuleRows() + "</div>" +
    '<details class="adder"><summary>Assign a whole domain</summary><div class="form">' +
      '<input id="dom-name" placeholder="efficientads.eu">' +
      '<select id="dom-offer">' + domainOfferOptions() + "</select>" +
    '</div><button class="btn primary wide" data-act="save-domain">Assign every inbox on this domain</button></details></section>';
  html += '<section class="card"><div class="card-head"><h2>LLM providers</h2>' +
    '<span class="badge">' + num((m.llm || []).length) + "</span></div>" +
    '<p class="muted">Any OpenAI-compatible endpoint. Test proves the key answers.</p>' +
    '<div class="set-list">' + llmRows() + "</div>" +
    '<details class="adder"><summary>Add an LLM provider</summary><div class="form">' +
      '<input id="llm-name" placeholder="Name">' +
      '<input id="llm-base" placeholder="Base URL, e.g. https://api.mistral.ai/v1">' +
      '<input id="llm-models" placeholder="Models, comma separated">' +
      '<input id="llm-key" type="password" placeholder="API key">' +
    '</div><button class="btn primary wide" data-act="set-add" data-kind="llm">Add provider</button></details></section>';
  html += '<section class="card"><div class="card-head"><h2>Email verifiers</h2>' +
    '<span class="badge">' + num((m.verifiers || []).length) + "</span></div>" +
    '<p class="muted">Verified leads use these first and rotate when one runs out. With none, MX is used.</p>' +
    '<div class="set-list">' + verifierRows() + "</div>" +
    '<details class="adder"><summary>Add a verifier</summary><div class="form">' +
      '<input id="vf-name" placeholder="Name">' +
      '<select id="vf-kind"><option value="zerobounce">ZeroBounce</option><option value="abstract">Abstract API</option>' +
        '<option value="hunter">Hunter</option><option value="neverbounce">NeverBounce</option>' +
        '<option value="generic">Other (JSON POST)</option></select>' +
      '<input id="vf-endpoint" placeholder="Endpoint URL (blank = provider default)">' +
      '<input id="vf-key" type="password" placeholder="API key">' +
      '<input id="vf-limit" inputmode="numeric" placeholder="Daily limit (0 = no cap)">' +
    '</div><button class="btn primary wide" data-act="set-add" data-kind="verifier">Add verifier</button></details></section>';
  html += '<section class="card"><div class="card-head"><h2>Offers</h2>' +
    '<span class="badge">' + num((m.offers || []).length) + "</span></div>" +
    '<div class="set-list">' + offerRows() + "</div>" +
    '<details class="adder"><summary>Add an offer</summary><div class="form">' +
      '<input id="of-name" placeholder="Offer name">' +
      '<input id="of-category" placeholder="Category">' +
      '<input id="of-keywords" placeholder="Match keywords, comma separated">' +
      '<input id="of-link" placeholder="Affiliate link">' +
      '<input id="of-commission" placeholder="Commission">' +
      '<input id="of-desc" placeholder="One-line description">' +
      '<input id="of-disclosure" placeholder="Disclosure">' +
    '</div><button class="btn primary wide" data-act="set-add" data-kind="offer">Add offer</button></details></section>';
  html += '<section class="card"><div class="card-head"><h2>Data files</h2>' +
    '<span class="badge">' + num((S.sources || []).length) + "</span></div>" +
    '<p class="muted">Leads live in CSV files. Every import lands in a file, and stage, replies and verification are written back into it.</p>' +
    '<div class="set-list">' + sourceRows() + "</div>" +
    '<button class="btn wide" data-act="sources-sync">Reload from files</button></section>';
  html += '<section class="card"><div class="card-head"><h2>Inbox</h2>' +
    '<span class="badge">' + (m.inbox ? m.inbox.length + " messages" : "not read") + "</span></div>" +
    '<button class="btn wide" data-act="mail-inbox"' + (m.inboxBusy ? " disabled" : "") + ">" +
      (m.inboxBusy ? "Reading..." : "Read recent inbox") + "</button>" +
    inboxList() + "</section>";
  return html;
}

function sourceRows() {
  const list = S.sources || [];
  if (!list.length) return '<div class="empty">No files yet. Import contacts or add found leads.</div>';
  return list.slice(0, 15).map((s) => {
    const live = /[\\/]live[\\/]/i.test(s.path || "");
    return '<div class="mailbox"><div class="mailbox-top"><b>' + esc(baseName(s.path)) + "</b>" +
      '<span class="chip">' + (live ? "live file" : "source") + "</span></div>" +
      '<div class="meta"><span class="mono">' + esc(s.path) + "</span>" +
      "<span>" + num(s.rows) + " rows</span>" +
      (s.offer_id ? "<span>" + esc(offerName(s.offer_id)) + "</span>" : "") + "</div></div>";
  }).join("");
}

function mailboxRows() {
  const list = (S.mail.boxes || []).slice().sort((a, b) =>
    (Number(b.active ? 1 : 0) - Number(a.active ? 1 : 0)) ||
    (Number(b.has_password ? 1 : 0) - Number(a.has_password ? 1 : 0)) ||
    (Number(a.id) - Number(b.id)));
  if (!list.length) return '<div class="empty">No mailboxes yet.</div>';
  const q = String(S.mail.q || "").toLowerCase();
  const filtered = q ? list.filter((b) =>
    String(b.from_email || "").toLowerCase().includes(q) ||
    String(b.name || "").toLowerCase().includes(q)) : list;
  const shown = S.mail.showAll ? filtered : filtered.slice(0, 6);
  let html = '<input id="mail-q" placeholder="Search mailboxes" value="' + esc(S.mail.q) + '">';
  html += '<div class="set-list" style="margin-top:8px">' + shown.map((b) =>
    '<div class="mailbox"><div class="mailbox-top"><b>' + esc(b.from_email || b.name || ("Mailbox " + b.id)) + "</b>" +
      '<button class="btn tiny" data-act="set-del" data-kind="mailbox" data-id="' + b.id + '">Delete</button></div>' +
      '<div class="meta"><span>' + esc(b.smtp_host || "no host") + "</span>" +
      "<span>" + (b.has_password ? (b.active ? "ready" : "inactive") : "no password") + "</span>" +
      "<span>" + num(b.daily_limit) + "/day</span>" +
      "<span>" + (b.custom ? "added" : "built-in") + "</span></div>" +
      (b.offer_source === "domain" ? '<div class="small">Offer from the domain rule for ' + esc(b.domain) + "</div>" : "") +
      '<select class="assign" data-assign="' + b.id + '" aria-label="Offer for this mailbox">' +
        assignOptions(b.offer_id) + "</select></div>").join("") + "</div>";
  if (filtered.length > shown.length) {
    html += '<button class="btn tiny" data-act="mail-more">Show all ' + num(filtered.length) + "</button>";
  }
  return html;
}

function assignOptions(current) {
  const offers = S.mail.offers || [];
  return '<option value="0"' + (!current ? " selected" : "") + ">No offer - any campaign</option>" +
    offers.map((o) => '<option value="' + o.id + '"' +
      (Number(current) === Number(o.id) ? " selected" : "") + ">" + esc(shortName(o.name)) + "</option>").join("");
}

function domainOfferOptions() {
  return '<option value="">Choose an offer</option>' + (S.mail.offers || []).map((o) =>
    '<option value="' + o.id + '">' + esc(shortName(o.name)) + "</option>").join("");
}

function domainRuleRows() {
  const rules = S.mail.domainRules || [];
  if (!rules.length) return '<div class="empty">No domain rules yet.</div>';
  return rules.map((r) =>
    '<div class="mailbox"><div class="mailbox-top"><b>' + esc(r.domain) + "</b>" +
      '<button class="btn tiny" data-act="domain-clear" data-domain="' + esc(r.domain) + '">Remove</button></div>' +
      '<div class="meta"><span>' + esc(offerName(r.offer_id)) + "</span></div></div>").join("");
}

function llmRows() {
  const list = (S.mail.llm || []).filter((p) => !p.hidden);
  if (!list.length) return '<div class="empty">No LLM providers yet.</div>';
  return list.map((p) =>
    '<div class="mailbox"><div class="mailbox-top"><b>' + esc(p.name) + "</b>" +
      '<span class="set-actions">' +
      '<button class="btn tiny" data-act="set-test" data-id="' + esc(p.id) + '">Test</button>' +
      '<button class="btn tiny" data-act="set-del" data-kind="llm" data-id="' + esc(p.id) + '">Delete</button></span></div>' +
      '<div class="meta"><span>' + esc(p.base) + "</span><span>" + esc((p.models || []).join(", ")) + "</span>" +
      "<span>" + (p.has_key ? "key set" : "no key") + "</span>" +
      "<span>" + (p.custom ? "added" : "built-in") + "</span></div></div>").join("");
}

function verifierRows() {
  const list = S.mail.verifiers || [];
  if (!list.length) return '<div class="empty">No verifier keys. MX checks are used.</div>';
  return list.map((v) =>
    '<div class="mailbox"><div class="mailbox-top"><b>' + esc(v.name) + "</b>" +
      '<button class="btn tiny" data-act="set-del" data-kind="verifier" data-id="' + v.id + '">Delete</button></div>' +
      '<div class="meta"><span>' + esc(v.kind) + "</span>" +
      "<span>" + num(v.used) + (v.daily_limit ? " / " + num(v.daily_limit) : "") + " used</span>" +
      (v.exhausted_ts ? "<span>out of quota - skipped 6 h</span>" : "") +
      "<span>" + (v.has_key ? "key set" : "no key") + "</span></div></div>").join("");
}

function offerRows() {
  const list = S.mail.offers || [];
  if (!list.length) return '<div class="empty">No offers yet.</div>';
  return list.map((o) => {
    const boxes = (S.mail.boxes || []).filter((b) => Number(b.offer_id) === Number(o.id)).length;
    return (
    '<div class="mailbox"><div class="mailbox-top"><b>' + esc(o.name) + "</b>" +
      '<button class="btn tiny" data-act="set-del" data-kind="offer" data-id="' + o.id + '">Delete</button></div>' +
      '<div class="meta"><span>' + esc(o.category || "no category") + "</span>" +
      (o.affiliate_url ? '<a class="link" href="' + esc(o.affiliate_url) + '" target="_blank" rel="noopener">link</a>' : "<span>no link</span>") +
      "<span>" + num(boxes) + " mailboxes</span>" +
      "<span>" + (o.custom ? "added" : "built-in") + "</span></div></div>");
  }).join("");
}

function inboxList() {
  if (!S.mail.inbox) return "";
  if (!S.mail.inbox.length) return '<div class="empty" style="margin-top:10px">No messages in the last 7 days.</div>';
  return '<div class="mail-list" style="margin-top:10px">' + S.mail.inbox.map((m) =>
    '<div class="mail-item"><b>' + esc(m.subject || "(no subject)") + "</b>" +
    '<div class="subject">' + esc(m.from || m.address || "") + "</div>" +
    '<div class="from">' + esc(m.mailbox || "") + " - " + esc(m.date || "") + "</div></div>").join("") + "</div>";
}

async function loadMail() {
  if (S.mail.loading) return;
  S.mail.loading = true;
  S.mail.error = "";
  if (S.tab === "mail") render();
  try {
    const data = await api("/api/settings");
    S.mail.boxes = data.mailboxes || [];
    S.mail.offers = data.offers || [];
    S.mail.llm = data.llm || [];
    S.mail.verifiers = data.verifiers || [];
    S.mail.sending = data.sending || null;
    S.mail.domainRules = data.domain_offers || [];
    S.mail.window = data.window || null;
    S.mail.loaded = true;
    loadSources();
  } catch (e) {
    S.mail.error = e.message;
  } finally {
    S.mail.loading = false;
    if (S.tab === "mail") render();
  }
}

async function refreshOffers() {
  try {
    const data = await api("/api/find/offers");
    S.offers = data.items || [];
    if (S.offer && !S.offers.some((o) => o.name === S.offer)) {
      S.offer = S.offers[0] ? S.offers[0].name : "";
    }
  } catch (e) {
    /* keep the list as it was */
  }
}

function settingsFields(kind) {
  if (kind === "mailbox") {
    return {
      name: val("mb-name"), from_name: val("mb-from-name"), from_email: val("mb-email"),
      smtp_host: val("mb-host"), smtp_port: val("mb-port"), smtp_user: val("mb-user"),
      smtp_pass: ($("mb-pass") && $("mb-pass").value) || "", daily_limit: val("mb-limit"),
    };
  }
  if (kind === "llm") {
    return { name: val("llm-name"), base: val("llm-base"), models: val("llm-models"),
             key: ($("llm-key") && $("llm-key").value) || "" };
  }
  if (kind === "verifier") {
    return { name: val("vf-name"), kind: val("vf-kind") || "generic", endpoint: val("vf-endpoint"),
             key: ($("vf-key") && $("vf-key").value) || "", daily_limit: val("vf-limit") };
  }
  return {
    name: val("of-name"), category: val("of-category"), keywords: val("of-keywords"),
    affiliate_url: val("of-link"), commission: val("of-commission"),
    description: val("of-desc"), disclosure: val("of-disclosure"),
  };
}

async function settingsAdd(kind) {
  if (S.mail.busy) return;
  const fields = settingsFields(kind);
  S.mail.busy = kind;
  S.mail.notice = "";
  render();
  try {
    await post("/api/settings", { action: "add", kind, fields });
    S.mail.notice = "Saved.";
    toast("Saved");
    if (kind === "offer") await refreshOffers();
    await loadMail();
  } catch (e) {
    toast(e.message, true);
  } finally {
    S.mail.busy = "";
    render();
  }
}

async function settingsDelete(kind, id) {
  if (!confirm("Delete this " + kind + "?")) return;
  try {
    await post("/api/settings", { action: "delete", kind, id });
    S.mail.notice = "Deleted.";
    if (kind === "offer") await refreshOffers();
    await loadMail();
    toast("Deleted");
  } catch (e) {
    toast(e.message, true);
  }
}

async function settingsTest(id) {
  toast("Testing the key...");
  try {
    const data = await post("/api/settings", { action: "test", kind: "llm", fields: { id } });
    toast(data.provider + " answered with " + data.model);
  } catch (e) {
    toast(e.message, true);
  }
}

async function importMailboxes() {
  toast("Importing mailboxes...");
  try {
    const data = await post("/api/settings", { action: "import_source" });
    S.mail.notice = "Imported " + num(data.added) + " new mailboxes, " +
      num(data.updated) + " refreshed. " + num(data.total) + " saved on this computer.";
    toast("Saved " + num(data.total) + " mailboxes");
    await loadMail();
  } catch (e) {
    toast(e.message, true);
  }
}

async function saveSending() {
  const fields = {
    window_start: val("send-start"), window_end: val("send-end"),
    weekdays_only: Boolean($("send-weekdays") && $("send-weekdays").checked),
    gap_seconds: val("send-gap"), batch_size: val("send-batch"),
  };
  try {
    await post("/api/settings", { action: "save_sending", fields });
    toast("Sending settings saved");
    await loadMail();
  } catch (e) {
    toast(e.message, true);
  }
}

async function saveKeys() {
  const fields = {};
  ["serper", "treg", "dnsniffer"].forEach((name) => {
    const value = val("key-" + name);
    if (value) fields[name] = value;
  });
  if (!Object.keys(fields).length) return toast("Paste at least one key.", true);
  try {
    await post("/api/settings", { action: "save_keys", fields });
    toast("Keys saved");
    await loadMail();
    await loadTools(true);
  } catch (e) {
    toast(e.message, true);
  }
}

async function assignMailbox(mailboxId, offerId) {
  try {
    await post("/api/settings", { action: "assign", fields: { mailbox_id: mailboxId, offer_id: offerId } });
    const offer = (S.mail.offers || []).find((o) => Number(o.id) === Number(offerId));
    toast(offer ? "Mailbox attached to " + shortName(offer.name) : "Mailbox detached from offers");
    await loadMail();
  } catch (e) {
    toast(e.message, true);
  }
}

async function saveDomainRule() {
  const domain = val("dom-name").trim();
  const offerId = val("dom-offer");
  if (!domain) return toast("Type a domain first.", true);
  if (!offerId) return toast("Choose an offer.", true);
  try {
    await post("/api/settings", { action: "assign_domain", fields: { domain, offer_id: offerId } });
    toast("Every inbox on " + domain + " now belongs to " + shortName(offerName(offerId)));
    await loadMail();
  } catch (e) {
    toast(e.message, true);
  }
}

async function clearDomainRule(domain) {
  if (!domain) return;
  try {
    await post("/api/settings", { action: "assign_domain", fields: { domain, offer_id: 0 } });
    toast("Removed the rule for " + domain);
    await loadMail();
  } catch (e) {
    toast(e.message, true);
  }
}

async function loadInbox() {
  if (S.mail.inboxBusy) return;
  S.mail.inboxBusy = true;
  render();
  try {
    const data = await api("/api/inbox?days=7&limit=30");
    S.mail.inbox = data.messages || [];
    toast(data.messages.length + " messages from " + data.mailboxes + " mailboxes");
  } catch (e) {
    toast(e.message, true);
  } finally {
    S.mail.inboxBusy = false;
    render();
  }
}

/* ---------------------------------------------------------------- sheets */
function closeSheets() {
  S.cand = null;
  S.writer = null;
  S.imp = null;
  renderSheet();
}

function renderSheet() {
  const el = $("sheet");
  if (S.cand) {
    el.classList.remove("hidden");
    el.innerHTML = candSheet();
  } else if (S.writer) {
    el.classList.remove("hidden");
    el.innerHTML = writerSheet();
  } else if (S.imp) {
    el.classList.remove("hidden");
    el.innerHTML = importSheet();
  } else {
    el.classList.add("hidden");
    el.innerHTML = "";
  }
}

function sendNote(c) {
  const p = c.send_preview || {};
  if (p.ok === false) return p.error || "";
  const parts = [];
  if (p.mailbox) parts.push("From " + (p.mailbox.from_email || p.mailbox.name || "a mailbox"));
  if (p.mailbox_note) parts.push(p.mailbox_note);
  if (p.window_open === false) parts.push(p.window_note || "The sending window is closed.");
  return parts.filter(Boolean).join(" - ");
}

function candSheet() {
  if (S.cand.loading) {
    return '<div class="sheet-card"><div class="loading"><span class="spin"></span>Reading the lead...</div></div>';
  }
  const c = S.cand.data;
  if (!c) return "";
  const meta = [c.industry, sizeLabel(c.size), c.country, c.city].filter(Boolean).join(" - ");
  const reasons = (c.score_reasons || []).slice(0, 6).map((r) => '<span class="chip">' + esc(r) + "</span>").join("");
  const blockers = (c.blockers || []).map((b) => '<span class="chip">' + esc(b) + "</span>").join("");
  const events = (c.events || []).map((e) => {
    const when = new Date(Number(e.ts || 0) * 1000).toLocaleString();
    return "<li><b>" + esc(e.kind) + "</b> " + esc(e.detail || "") + "<br><small>" + esc(when) + "</small></li>";
  }).join("") || "<li>No events yet.</li>";
  const note = sendNote(c);
  return '<div class="sheet-card">' +
    '<div class="sheet-head"><div><h3>' + esc(c.company || c.domain || c.email) + "</h3>" +
      '<p>' + esc(meta || c.domain || "") + "</p></div>" +
      '<button class="sheet-close" data-act="sheet-close" aria-label="Close">x</button></div>' +
    '<div class="chips"><span class="tag ' + esc(c.stage || "") + '">' + esc(c.stage || "") + "</span>" +
      verifyBadge(c) + '<span class="chip">score ' + (c.score || 0) + "</span>" +
      (c.tier ? '<span class="chip">tier ' + esc(c.tier) + "</span>" : "") + "</div>" +
    '<dl class="kv">' +
      "<dt>Person</dt><dd>" + esc(c.person || "-") + "</dd>" +
      "<dt>Email</dt><dd>" + esc(c.email || "-") + "</dd>" +
      "<dt>Title</dt><dd>" + esc(c.title || "-") + "</dd>" +
      "<dt>Domain</dt><dd>" + esc(c.domain || "-") + "</dd>" +
      "<dt>Why</dt><dd>" + esc(c.reason || "-") + "</dd>" +
    "</dl>" +
    (reasons ? '<div class="chips">' + reasons + "</div>" : "") +
    (blockers ? '<p class="small" style="margin-top:6px">Blockers: ' + blockers + "</p>" : "") +
    '<div class="hr"></div>' +
    '<div class="card-head"><h2>Writer</h2><span class="badge">' + esc(S.cand.offer ? shortName(S.cand.offer) : "") + "</span></div>" +
    '<div class="seg">' + ["Pain", "Signal", "Proof"].map((a) =>
      '<button class="' + ((S.cand.angle || "Signal") === a ? "on" : "") +
      '" data-act="cand-write" data-angle="' + a + '">' + a + "</button>").join("") + "</div>" +
    '<input class="subject-line" id="cand-subject" placeholder="Subject" value="' + esc(c.email_subject || "") + '">' +
    '<textarea class="body-box" id="cand-body" placeholder="Write or generate the email">' + esc(c.email_body || "") + "</textarea>" +
    '<div class="words" id="cand-words">' + (String(c.email_body || "").trim() ? String(c.email_body).trim().split(/\s+/).length : 0) + " words</div>" +
    (note ? '<p class="note">' + esc(note) + "</p>" : "") +
    '<div class="sheet-actions">' +
      '<button class="btn primary" data-act="cand-send-now">Send Email</button>' +
      '<button class="btn" data-act="cand-write-it">Write It</button>' +
      '<button class="btn" data-act="sheet-close">Close</button>' +
    "</div>" +
    '<div class="section-label">History</div><ul class="events">' + events + "</ul>" +
    "</div>";
}

function writerSheet() {
  const w = S.writer;
  if (!w) return "";
  const ex = (w.examples && w.examples[w.angle]) || null;
  const angles = ["Pain", "Signal", "Proof"].map((a) =>
    '<button class="' + (w.angle === a ? "on" : "") + '" data-act="write-angle" data-angle="' + a + '">' + a + "</button>").join("");
  return '<div class="sheet-card">' +
    '<div class="sheet-head"><div><h3>' + esc(w.item.company || w.item.domain || "Email draft") + "</h3>" +
      '<p>' + esc(shortName(w.offer || "")) + " - " + esc(w.angle) + " angle</p></div>" +
      '<button class="sheet-close" data-act="sheet-close" aria-label="Close">x</button></div>' +
    '<div class="seg">' + angles + "</div>" +
    (ex && ex.ok === false ? '<div class="callout err">' + esc(ex.error) + "</div>" : "") +
    '<input class="subject-line" id="write-subject" placeholder="Subject" value="' + esc((ex && ex.subject) || w.subject || "") + '">' +
    '<textarea class="body-box" id="write-body" placeholder="Email body">' + esc((ex && ex.body) || w.body || "") + "</textarea>" +
    '<div class="words">' + ((ex && ex.words) || 0) + " words</div>" +
    '<div class="sheet-actions">' +
      '<button class="btn primary" data-act="write-send">Send Email</button>' +
      '<button class="btn" data-act="write-draft">Write It</button>' +
      '<button class="btn" data-act="sheet-close">Close</button>' +
    "</div></div>";
}

/* ---------------------------------------------------------------- actions */
async function chooseOffer(name) {
  S.offer = name;
  S.readOffer = name;
  S.brief = { offer: name, size: (S.brief && S.brief.size) || "", country: (S.brief && S.brief.country) || "" };
  S.domain = "";
  S.items = [];
  S.total = 0;
  S.searched = false;
  S.comp.stage = "all";
  S.comp.rows = [];
  S.comp.counts = {};
  S.error = "";
  localStorage.setItem("ls_offer", name);
  S.radarOffer = name;
  S.hunt.offer = name;
  render();
  await search(false);
  await loadCompanies();
}

async function search(more) {
  if (S.busy) return;
  const size = $("size") ? $("size").value : ((S.brief && S.brief.size) || "");
  const country = $("country") ? $("country").value.trim() : ((S.brief && S.brief.country) || "");
  if (!S.offer && !(S.brief && (S.brief.keywords || []).length)) {
    toast("Pick an offer first.", true);
    return;
  }
  S.busy = true;
  S.error = "";
  if (!more) {
    S.offset = 0;
    S.items = [];
    S.searched = false;
  }
  S.brief = Object.assign({}, S.brief || {}, { offer: S.offer || "", size, country });
  render();
  try {
    const data = await post("/api/find/search", {
      brief: S.brief, limit: 50, offset: more ? S.offset + S.items.length : 0,
    });
    S.items = more ? S.items.concat(data.items || []) : (data.items || []);
    S.total = data.total || 0;
    S.took = data.took_ms || 0;
    S.offset = data.offset || 0;
    S.searched = true;
    await loadFindStates();
  } catch (e) {
    S.error = e.message;
  } finally {
    S.busy = false;
    render();
  }
}

async function analyze() {
  const domain = (($("domain") && $("domain").value) || S.domain).trim();
  if (!domain) return toast("Type a domain first.", true);
  const offer = ($("read-offer") && $("read-offer").value) || S.readOffer || S.offer;
  S.domain = domain;
  S.readOffer = offer;
  S.busy = true;
  S.error = "";
  render();
  try {
    const data = await post("/api/find/analyze", { domain, offer });
    S.brief = data.brief || null;
    S.offer = (data.brief && data.brief.offer) || "";
    S.items = [];
    S.total = 0;
    S.searched = false;
    S.busy = false;
    render();
    if (S.offer || (S.brief && (S.brief.keywords || []).length)) await search(false);
  } catch (e) {
    S.busy = false;
    S.error = e.message;
    render();
  }
}

async function importLeads() {
  if (!S.offer) return toast("Pick an offer first, so the leads land in the right pipeline.", true);
  if (!S.items.length || S.importing) return;
  const picks = S.items.filter((it) => String(it.email || "").trim());
  if (!picks.length) return toast("None of these has an email yet. Verify or hunt first.", true);
  S.importing = true;
  render();
  try {
    const data = await postImport(picks, S.offer);
    picks.forEach((it) => { it.added = true; });
    toast(data.added + " added to Leads" + (data.skipped ? ", " + data.skipped + " already there" : ""));
  } catch (e) {
    toast(e.message, true);
  } finally {
    S.importing = false;
    render();
  }
}

async function verifyAll() {
  const huntItems = (S.hunt.job && S.hunt.job.items) || [];
  const targets = [];
  S.items.forEach((it) => { if (String(it.email || "").trim()) targets.push(it); });
  huntItems.forEach((it) => { if (String(it.email || "").trim()) targets.push(it); });
  ((S.comp && S.comp.rows) || []).forEach((it) => { if (String(it.email || "").trim()) targets.push(it); });
  if (!targets.length) return toast("No loaded emails to check.", true);
  const emails = Array.from(new Set(targets.map((it) => String(it.email).trim().toLowerCase()))).slice(0, 200);
  S.busy = true;
  render();
  try {
    const data = await post("/api/verify", { emails, offer_id: offerIdOf(S.offer) });
    const seen = {};
    (data.items || []).forEach((r) => { seen[String(r.email).toLowerCase()] = r; });
    targets.forEach((it) => {
      const hit = seen[String(it.email).trim().toLowerCase()];
      if (hit) {
        it.verify_status = hit.status;
        it.verify_detail = hit.detail;
      }
    });
    await loadFindStates();
    await loadCompanies();
    toast("Checked " + data.checked + ": " + countsText(data.results) +
      (data.saved ? " - saved to " + data.saved + " leads" : ""));
  } catch (e) {
    toast(e.message, true);
  } finally {
    S.busy = false;
    render();
  }
}

async function writeItem(i) {
  const item = S.items[i];
  if (!item) return;
  try {
    const data = await post("/api/write/sample", { item, offer: S.offer });
    const angle = data.default || "Pain";
    S.writer = { item, offer: S.offer, examples: data.examples || {}, angle, subject: "", body: "" };
    renderSheet();
  } catch (e) {
    toast(e.message, true);
  }
}

async function writeDraft() {
  const w = S.writer;
  if (!w) return;
  try {
    const data = await post("/api/write/sample", { item: w.item, offer: w.offer || S.offer });
    const ex = (data.examples || {})[w.angle] || (data.examples || {})[data.default];
    if (!ex || ex.ok === false) return toast((ex && ex.error) || "Could not write that angle.", true);
    w.subject = ex.subject;
    w.body = ex.body;
    renderSheet();
    toast(w.angle + " draft ready - " + ex.words + " words.");
  } catch (e) {
    toast(e.message, true);
  }
}

async function writeSend() {
  const w = S.writer;
  if (!w) return;
  const email = String(w.item.email || "").trim();
  if (!email) return toast("No email on this lead.", true);
  if (!S.offer) return toast("Pick an offer first.", true);
  const subject = val("write-subject") || w.subject || "";
  const body = ($("write-body") && $("write-body").value) || w.body || "";
  if (!subject.trim() || !body.trim()) return toast("Write the email first.", true);
  try {
    await post("/api/find/import", { offer: S.offer, items: [Object.assign({}, w.item, { email })] });
    const found = await api("/api/candidate?offer_id=" + encodeURIComponent(offerIdOf(S.offer)) +
      "&email=" + encodeURIComponent(email));
    const id = found.candidate.id;
    await post("/api/update_email", { id, subject, body });
    const sent = await post("/api/send", { id, confirm: true, force: true });
    toast(sent.sent ? "Sent to " + email : "Not sent: " + (sent.error || "check the mailbox"));
    closeSheets();
    if (S.tab === "find") loadCompanies();
  } catch (e) {
    toast("Not sent: " + e.message, true);
  }
}

async function openCandidate(id) {
  S.cand = { loading: true, id };
  renderSheet();
  try {
    const data = await api("/api/candidate?id=" + encodeURIComponent(id));
    const cand = data.candidate;
    S.cand = { data: cand, offer: (cand.offer && cand.offer.name) || offerName(cand.offer_id) };
  } catch (e) {
    S.cand = null;
    toast(e.message, true);
  }
  renderSheet();
}

async function candWrite(angle) {
  if (!S.cand || !S.cand.data) return;
  const c = S.cand.data;
  S.cand.angle = angle || "Signal";
  try {
    const data = await post("/api/write/sample", { item: c, offer: S.cand.offer || S.offer });
    const ex = (data.examples || {})[S.cand.angle] || (data.examples || {})[data.default];
    if (!ex || ex.ok === false) return toast((ex && ex.error) || "Could not write that angle.", true);
    c.email_subject = ex.subject;
    c.email_body = ex.body;
    renderSheet();
    toast(S.cand.angle + " draft ready - " + ex.words + " words.");
  } catch (e) {
    toast(e.message, true);
  }
}

function candWriteIt() {
  return candWrite((S.cand && S.cand.angle) || "Signal");
}

async function candSendNow() {
  if (!S.cand || !S.cand.data) return;
  const c = S.cand.data;
  if (!String(c.email || "").trim()) return toast("No email on this lead.", true);
  const subject = val("cand-subject");
  const body = ($("cand-body") && $("cand-body").value) || "";
  if (!subject || !body.trim()) return toast("Write the email first.", true);
  try {
    await post("/api/update_email", { id: c.id, subject, body });
    const sent = await post("/api/send", { id: c.id, confirm: true, force: true });
    toast(sent.sent ? "Sent to " + c.email : "Not sent: " + (sent.error || "check the mailbox"));
    await openCandidate(c.id);
    if (S.tab === "find") loadCompanies();
  } catch (e) {
    toast("Not sent: " + e.message, true);
  }
}

/* ---------------------------------------------------------------- import */
const CONTACT_EXT = /\.(csv|tsv|txt|vcf|vcard|eml|md|json|html?|xml|log)$/i;
const EMAIL_RE = /[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}/gi;

function cleanName(value) {
  const v = String(value || "").replace(/["<>]/g, "").trim();
  if (!v || v.length < 2 || v.length > 60) return "";
  if (v.includes("@") || /https?:/i.test(v)) return "";
  if (!/[a-z]/i.test(v)) return "";
  return v;
}

function parseContacts(text, filename) {
  const found = new Map();
  const push = (email, name, title) => {
    const key = String(email || "").toLowerCase();
    if (!key.includes("@")) return;
    const prev = found.get(key);
    if (prev) {
      if (!prev.contact && name) prev.contact = name;
      if (!prev.title && title) prev.title = title;
      return;
    }
    const domain = key.split("@")[1] || "";
    const label = domain.replace(/^www\./, "").split(".")[0] || "";
    found.set(key, {
      email: key,
      contact: name || "",
      title: title || "",
      domain,
      company: label ? label.charAt(0).toUpperCase() + label.slice(1) : domain,
      why: "imported from " + (filename || "a file"),
    });
  };
  const blocks = String(text || "").split(/BEGIN:VCARD/i).slice(1);
  for (const card of blocks) {
    const fn = (card.match(/^FN[^:]*:(.*)$/im) || [])[1] || "";
    const org = (card.match(/^ORG[^:]*:(.*)$/im) || [])[1] || "";
    const title = (card.match(/^TITLE[^:]*:(.*)$/im) || [])[1] || "";
    for (const mail of (card.match(EMAIL_RE) || [])) push(mail, cleanName(fn) || cleanName(org), cleanName(title));
  }
  for (const line of String(text || "").split(/\r?\n/)) {
    if (/^(BEGIN|END):VCARD/i.test(line)) continue;
    const mails = line.match(EMAIL_RE) || [];
    if (!mails.length) continue;
    let name = "";
    for (const cell of line.split(/[;,\t|]/)) {
      const candidate = cleanName(cell.replace(/^["']+|["']+$/g, ""));
      if (candidate) { name = candidate; break; }
    }
    if (!name) name = cleanName(line.split(/[<(]/)[0]);
    for (const mail of mails) push(mail, name, "");
  }
  return Array.from(found.values());
}

function readTextFile(file) {
  return new Promise((resolve) => {
    if (!file || file.size > 3 * 1024 * 1024) return resolve("");
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result || ""));
    reader.onerror = () => resolve("");
    reader.readAsText(file);
  });
}

async function handleContactFiles(files) {
  const list = Array.from(files || []).filter((f) => CONTACT_EXT.test(f.name) && f.size <= 3 * 1024 * 1024);
  if (!list.length) return toast("No readable contact files in that selection.", true);
  const take = list.slice(0, 400);
  S.imp = { items: [], busy: true, scanned: 0, total: take.length, error: "" };
  renderSheet();
  const all = [];
  for (let i = 0; i < take.length; i++) {
    const text = await readTextFile(take[i]);
    for (const item of parseContacts(text, take[i].name)) all.push(item);
    S.imp.scanned = i + 1;
    if (i % 4 === 0) renderSheet();
  }
  const seen = new Set();
  const items = [];
  for (const item of all) {
    if (seen.has(item.email)) continue;
    seen.add(item.email);
    items.push(item);
  }
  S.imp = {
    items, busy: false, scanned: take.length, total: take.length,
    error: items.length ? "" : "No email addresses found in those files.",
  };
  renderSheet();
}

async function addImported() {
  if (!S.imp || S.imp.busy) return;
  if (!S.offer) return toast("Pick an offer first, so the contacts land in the right pipeline.", true);
  if (!S.imp.items.length) return;
  S.imp.busy = true;
  renderSheet();
  try {
    const data = await postImport(S.imp.items, S.offer);
    toast(data.added + " contacts added" + (data.updated ? ", " + data.updated + " updated" : "") +
      (data.skipped ? ", " + data.skipped + " already there" : ""));
    S.imp = null;
    await loadCompanies();
    await loadSources();
    await loadFindStates();
  } catch (e) {
    S.imp.busy = false;
    S.imp.error = e.message;
  }
  renderSheet();
}

function fmtSize(bytes) {
  const n = Number(bytes || 0);
  if (n > 1024 * 1024) return (n / 1024 / 1024).toFixed(1) + " MB";
  if (n > 1024) return Math.round(n / 1024) + " KB";
  return n + " B";
}

function importerSheet(imp) {
  const offer = S.offer ? shortName(S.offer) : "pick an offer first";
  const busy = Boolean(imp.picking);
  return '<div class="sheet-card">' +
    '<div class="sheet-head"><div><h3>Import contacts</h3>' +
      '<p>CSV, TSV, vCard, TXT, EML, JSON or HTML. They land in ' + esc(offer) + '.</p></div>' +
      '<button class="sheet-close" data-act="sheet-close" aria-label="Close">x</button></div>' +
    '<button class="drop" data-act="imp-pick"' + (busy ? " disabled" : "") + '>' +
      '<span class="big">' + (busy ? "Waiting for the file window..." : "Choose files") + '</span>' +
      '<span class="small">A normal file window opens. Pick one or more contact files.</span>' +
    '</button>' +
    '<div class="sheet-actions" style="margin-top:8px">' +
      '<button class="btn" data-act="imp-pick-folder"' + (busy ? " disabled" : "") + '>Choose a folder</button>' +
    "</div>" +
    '<label class="field" style="margin-top:12px"><span>Or type a path on this computer</span>' +
      '<input id="imp-path" placeholder="C:\\Users\\...\\leads.csv or a folder" value="' + esc(imp.path || "") + '"></label>' +
    '<button class="btn primary wide" data-act="imp-path-run"' + (busy ? " disabled" : "") + ">Read this path</button>" +
    (imp.error ? '<p class="result-note" style="color:var(--red)">' + esc(imp.error) + "</p>" : "") +
    '<p class="small">The file is read where it sits; nothing is uploaded. Stage, replies and verification are written back into the same file.</p>' +
    "</div>";
}

function openImporter() {
  S.imp = { pick: true, path: "", error: "" };
  renderSheet();
}

async function pickFiles(folder) {
  if (!S.offer) return toast("Pick an offer first.", true);
  if (S.imp && S.imp.picking) return;
  S.imp = Object.assign({}, S.imp || {}, { pick: true, picking: true, error: "" });
  renderSheet();
  try {
    const data = await post("/api/dialog/pick", {
      title: folder ? "Choose a folder of contacts" : "Choose contact files",
      multi: !folder,
      folder: Boolean(folder),
      extensions: ["csv", "tsv", "txt", "vcf", "vcard", "eml", "md", "json", "html", "htm", "xml", "log"],
    });
    if (!data.ok) throw new Error(data.error || "The file window failed.");
    const picked = data.paths || [];
    if (!picked.length) {
      S.imp = Object.assign({}, S.imp || {}, { pick: true, picking: false });
      renderSheet();
      return;
    }
    if (folder) importPaths({ folder: picked[0] });
    else importPaths({ paths: picked });
  } catch (e) {
    S.imp = Object.assign({}, S.imp || {}, { pick: true, picking: false, error: e.message });
    renderSheet();
  }
}

function importTypedPath() {
  const path = val("imp-path").trim();
  if (!path) return toast("Type a file or folder path first.", true);
  if (!S.offer) return toast("Pick an offer first.", true);
  importPaths({ paths: [path] });
}

async function importPaths(body) {
  if (!S.offer) return toast("Pick an offer first.", true);
  S.imp = Object.assign({}, S.imp, { busy: true, error: "" });
  renderSheet();
  try {
    const data = await post("/api/files/import", Object.assign({ offer: S.offer }, body));
    S.imp = {
      items: data.items || [], domains: data.domains || [], files: data.files || [],
      busy: false, scanned: (data.files || []).length, total: (data.files || []).length,
      error: data.total ? "" : "No emails or company domains found in those files.",
    };
  } catch (e) {
    S.imp = Object.assign({}, S.imp, { busy: false, error: e.message });
  }
  renderSheet();
}

async function huntImported() {
  const imp = S.imp;
  if (!imp || !(imp.domains || []).length) return;
  if (!S.offer) return toast("Pick an offer first.", true);
  const items = imp.domains.slice(0, 200);
  try {
    const data = await post("/api/hunt/domains", { offer: S.offer, items, limit: 200 });
    S.hunt.jobId = data.job_id;
    S.hunt.job = { status: "running", stage: "starting", checked: 0, total: data.total,
                   found: 0, valid_found: 0, items: [], offer: data.offer };
    closeSheets();
    startHuntPolling();
    toast("Hunting " + data.total + " company sites. You can stop it and still add what it found.");
  } catch (e) {
    toast(e.message, true);
  }
}

function importSheet() {
  const imp = S.imp || {};
  if (imp.pick || imp.picking) return importerSheet(imp);
  if (imp.busy) {
    const pct = imp.total ? Math.round((imp.scanned || 0) / imp.total * 100) : 0;
    return '<div class="sheet-card">' +
      '<div class="sheet-head"><div><h3>Reading contacts</h3><p>' + (imp.scanned || 0) + " / " + (imp.total || 0) + ' files</p></div>' +
      '<button class="sheet-close" data-act="sheet-close" aria-label="Close">x</button></div>' +
      '<div class="progress"><span style="width:' + pct + '%"></span></div></div>';
  }
  const items = imp.items || [];
  const domains = imp.domains || [];
  const preview = items.slice(0, 8).map((it) =>
    '<div class="mail-item"><b>' + esc(it.contact || it.company) + '</b><span>' + esc(it.email) + "</span></div>").join("") +
    domains.slice(0, 5).map((it) =>
      '<div class="mail-item"><b>' + esc(it.company || it.domain) + '</b><span>' + esc(it.domain) + " - no email</span></div>").join("");
  return '<div class="sheet-card">' +
    '<div class="sheet-head"><div><h3>' + num(items.length + domains.length) + ' contacts found</h3>' +
      '<p>' + num(items.length) + " with email" + (domains.length ? " - " + num(domains.length) + " companies without email" : "") +
      " - " + (S.offer ? "they land in " + esc(shortName(S.offer)) : "pick an offer first") + "</p></div>" +
      '<button class="sheet-close" data-act="sheet-close" aria-label="Close">x</button></div>' +
    (imp.error ? '<p class="result-note" style="color:var(--red)">' + esc(imp.error) + "</p>" : "") +
    (preview ? '<div class="mail-list">' + preview + "</div>" : "") +
    '<div class="sheet-actions">' +
      '<button class="btn primary" data-act="imp-add"' + (items.length ? "" : " disabled") + ">Add " + items.length + " to Leads</button>" +
      (domains.length ? '<button class="btn" data-act="imp-hunt">Hunt emails on ' + Math.min(domains.length, 200) + ' sites</button>' : "") +
      '<button class="btn" data-act="sheet-close">Discard</button>' +
    "</div></div>";
}

/* ---------------------------------------------------------------- events */
document.addEventListener("click", (ev) => {
  if (ev.target && ev.target.id === "sheet") { closeSheets(); return; }
  const el = ev.target.closest("[data-act]");
  if (!el) return;
  const act = el.dataset.act;
  const i = Number(el.dataset.i || -1);
  if (act === "tab") setTab(el.dataset.tab);
  else if (act === "offer") chooseOffer(el.dataset.name || "");
  else if (act === "install-app") installApp();
  else if (act === "analyze") analyze();
  else if (act === "search") search(false);
  else if (act === "more") search(true);
  else if (act === "import") importLeads();
  else if (act === "verify-all") verifyAll();
  else if (act === "write-item") writeItem(i);
  else if (act === "chat-send") sendChat(val("chat-text"));
  else if (act === "chat-suggest") sendChat(el.dataset.text || "");
  else if (act === "toggle-min") { S.min = !S.min; render(); }
  else if (act === "radar-scan") scanRadar();
  else if (act === "hunt-start") startHunt();
  else if (act === "hunt-stop") post("/api/hunt/stop", { job_id: S.hunt.jobId }).then(() => toast("Stopping the hunt")).catch((e) => toast(e.message, true));
  else if (act === "hunt-import") addValid();
  else if (act === "import-open") openImporter();
  else if (act === "add-valid") addValid();
  else if (act === "company-stage") { S.comp.stage = el.dataset.stage || "all"; loadCompanies(); }
  else if (act === "run-all") runAll();
  else if (act === "scan-open") pickFiles(true);
  else if (act === "imp-add") addImported();
  else if (act === "imp-pick") pickFiles(false);
  else if (act === "imp-pick-folder") pickFiles(true);
  else if (act === "imp-path-run") importTypedPath();
  else if (act === "imp-hunt") huntImported();
  else if (act === "radar-filter") radarFilter(el.dataset.kind || "", el.dataset.value || "");
  else if (act === "radar-clear") clearRadarFilter(el.dataset.kind || "all");
  else if (act === "replies-check") checkRepliesNow();
  else if (act === "enrich") enrichCompanies();
  else if (act === "enrich-deep") enrichCompanies(true);
  else if (act === "warc-enrich") warcEnrich();
  else if (act === "warc-stop") stopWarc();
  else if (act === "rt-add") rtAdd();
  else if (act === "rt-scan") rtScan(Number(el.dataset.id || 0));
  else if (act === "rt-scan-all") rtScan(0);
  else if (act === "rt-dorks") rtDorks();
  else if (act === "rt-del") rtDelete(Number(el.dataset.id || 0));
  else if (act === "rt-add-leads") rtAddLeads();
  else if (act === "osm-search") osmRun();
  else if (act === "osm-import") osmImport();
  else if (act === "treg-verify") tregRun();
  else if (act === "treg-add") tregAdd();
  else if (act === "dns-check") dnsRun();
  else if (act === "sources-sync") syncSources();
  else if (act === "mail-inbox") loadInbox();
  else if (act === "set-add") settingsAdd(el.dataset.kind || "offer");
  else if (act === "set-del") settingsDelete(el.dataset.kind || "offer", el.dataset.id);
  else if (act === "import-mailboxes") importMailboxes();
  else if (act === "upg-cat") { S.upg.cat = el.dataset.cat || ""; render(); window.scrollTo({ top: 0, behavior: "smooth" }); }
  else if (act === "set-test") settingsTest(el.dataset.id);
  else if (act === "save-domain") saveDomainRule();
  else if (act === "domain-clear") clearDomainRule(el.dataset.domain || "");
  else if (act === "save-sending") saveSending();
  else if (act === "save-keys") saveKeys();
  else if (act === "outreach-start") startOutreach();
  else if (act === "outreach-force") { S.outreach.forceOffer = false; startOutreach(true); }
  else if (act === "outreach-stop") stopOutreach();
  else if (act === "mail-more") { S.mail.showAll = true; render(); }
  else if (act === "pipe-open") openCandidate(el.dataset.id);
  else if (act === "sheet-close") closeSheets();
  else if (act === "write-angle") { S.writer.angle = el.dataset.angle || "Pain"; renderSheet(); }
  else if (act === "write-draft") writeDraft();
  else if (act === "write-send") writeSend();
  else if (act === "cand-write") candWrite(el.dataset.angle || "Signal");
  else if (act === "cand-write-it") candWriteIt();
  else if (act === "cand-send-now") candSendNow();
});

document.addEventListener("keydown", (ev) => {
  if (ev.key === "Escape") { closeSheets(); return; }
  if (ev.key !== "Enter") return;
  const id = ev.target && ev.target.id;
  if (id === "chat-text") { ev.preventDefault(); sendChat(val("chat-text")); }
  else if (id === "domain") { ev.preventDefault(); analyze(); }
});

document.addEventListener("input", (ev) => {
  const id = ev.target && ev.target.id;
  if (!id) return;
  if (id === "domain") S.domain = ev.target.value;
  else if (id === "country") S.brief = Object.assign({}, S.brief || {}, { country: ev.target.value });
  else if (id === "mail-q") {
    S.mail.q = ev.target.value;
    render();
    const box = $("mail-q");
    if (box) { box.focus(); box.setSelectionRange(box.value.length, box.value.length); }
  }
  else if (id === "cand-body") {
    if (S.cand && S.cand.data) S.cand.data.email_body = ev.target.value;
    const words = $("cand-words");
    if (words) words.textContent = (ev.target.value.trim() ? ev.target.value.trim().split(/\s+/).length : 0) + " words";
  } else if (id === "cand-subject") {
    if (S.cand && S.cand.data) S.cand.data.email_subject = ev.target.value;
  } else if (id === "write-body") {
    if (S.writer) S.writer.body = ev.target.value;
  } else if (id === "write-subject") {
    if (S.writer) S.writer.subject = ev.target.value;
  }
});

document.addEventListener("change", (ev) => {
  const id = ev.target && ev.target.id;
  const assign = ev.target && ev.target.closest && ev.target.closest("[data-assign]");
  if (assign) { assignMailbox(assign.dataset.assign, assign.value); return; }
  if (id === "radar-size") S.radarSize = ev.target.value;
  else if (id === "radar-offer") S.radarOffer = ev.target.value;
  else if (id === "hunt-size") S.hunt.size = ev.target.value;
  else if (id === "hunt-offer") S.hunt.offer = ev.target.value;
  else if (id === "read-offer") S.readOffer = ev.target.value;
  else if (id === "size") S.brief = Object.assign({}, S.brief || {}, { size: ev.target.value });
  else if (id === "dns-mode") S.rt.dnsMode = ev.target.value;
  else if (id === "contact-files" || id === "contact-dir") { handleContactFiles(ev.target.files); ev.target.value = ""; }
});

let installEvent = null;
window.addEventListener("beforeinstallprompt", (ev) => {
  ev.preventDefault();
  installEvent = ev;
  S.canInstall = true;
  if (S.tab === "mail") render();
});

async function installApp() {
  if (!installEvent) return;
  installEvent.prompt();
  try { await installEvent.userChoice; } catch (e) { /* the person closed it */ }
  installEvent = null;
  S.canInstall = false;
  render();
}

if ("serviceWorker" in navigator &&
    (location.protocol === "https:" || location.hostname === "localhost" || location.hostname === "127.0.0.1")) {
  navigator.serviceWorker.register("/find/sw.js").catch(() => {});
}

boot();
