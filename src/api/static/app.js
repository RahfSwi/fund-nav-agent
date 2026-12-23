"use strict";
// Everything from the document is untrusted text: it is only ever put on the page with textContent.

const $ = (id) => document.getElementById(id);
const state = { file: null, terms: null, defaults: null, request: null, readId: 0 };

function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (k === "class") node.className = v;
    else if (k === "dir") node.dir = v;
    else node.setAttribute(k, v);
  }
  for (const c of children) node.append(c instanceof Node ? c : document.createTextNode(c ?? ""));
  return node;
}
const money = (v) => Number(v).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const label = (s) => String(s ?? "").replaceAll("_", " ");

function showError(message, problems = []) {
  const box = $("banner");
  box.replaceChildren(el("strong", {}, message));
  if (problems.length) box.append(el("ul", {}, ...problems.map((p) => el("li", {}, p))));
  box.hidden = false;
  box.scrollIntoView({ behavior: "smooth", block: "nearest" });
}
const clearError = () => { $("banner").hidden = true; };

async function api(path, options) {
  let response;
  try {
    response = await fetch(path, options);
  } catch (_) {   // the browser could not reach the server at all (not an error answer from it)
    throw Object.assign(new Error("Could not reach the server. Is `python app.py` still running in its terminal window? "
      + "Start it again, then reload this page."), { problems: [] });
  }
  if (response.ok) return response;
  let detail = response.statusText, problems = [];
  try {
    const data = await response.json();
    if (Array.isArray(data.detail)) detail = data.detail.map((d) => `${(d.loc || []).slice(1).join(".")}: ${d.msg}`).join("; ");
    else if (data.detail) detail = data.detail;
    problems = data.problems || [];
  } catch (_) { /* not JSON */ }
  throw Object.assign(new Error(detail), { problems });
}

function busy(button, status, text) {
  button.disabled = Boolean(text);
  status.textContent = text || "";
}

// ---------------------------------------------------------------- step 1: read the document
function setFile(file, name) {
  state.readId++;
  state.file = file;
  $("fileName").textContent = name || file.name;
  resetReading();
  busy($("readBtn"), $("readStatus"), "");
}

function resetReading() {
  approvedFees=emptyFeeEdits();
  setFeeEditor(null);
  state.terms = null;
  expandedTerm = null;
  showAllTerms = false;
  rulesComparison = null;
  visibleTerms = [];
  $("search").value = $("pageFilter").value = "";
  $("sourceBtn").hidden = !state.file;
  $("readTag").textContent = "Awaiting reading";
  $("workspaceTitle").textContent = "Fund NAV workspace";
  document.querySelector(".rail").hidden = true;
  $("workbook").hidden = $("resultsLink").hidden = true;
  $("inputNotice").textContent = "";
  state.request = null;
  state.invoices = null;
  $("approveModelFees").checked = false;
  $("comparisonStatus").textContent = "";
  for (const id of ["termsOut", "step2", "step3", "step4", "invoiceOut"]) $(id).hidden = true;
}

$("file").addEventListener("change", (e) => { if (e.target.files[0]) setFile(e.target.files[0]); });
const drop = $("drop");
["dragover", "dragenter"].forEach((t) => drop.addEventListener(t, (e) => { e.preventDefault(); drop.classList.add("over"); }));
["dragleave", "drop"].forEach((t) => drop.addEventListener(t, (e) => { e.preventDefault(); drop.classList.remove("over"); }));
drop.addEventListener("drop", (e) => { if (e.dataTransfer.files[0]) setFile(e.dataTransfer.files[0]); });

$("sampleBtn").addEventListener("click", async () => {
  clearError();
  try {
    const blob = await (await api("/api/v1/sample")).blob();
    setFile(blob, "SNB-Capital-Real-Estate-Fund-Terms-AR.pdf (bundled public sample)");
  } catch (e) { showError(e.message); }
});

$("readBtn").addEventListener("click", async () => {
  clearError();
  if (!state.file) return showError("Choose a Terms and Conditions PDF first.");
  resetReading();
  const readId = ++state.readId;
  const isCurrent = () => readId === state.readId;
  const compareRules = $("compareRules").checked;
  const upload = { method: "POST", headers: { "Content-Type": "application/pdf" }, body: state.file };
  busy($("readBtn"), $("readStatus"), "Reading with MODEL…");
  const modelReading = api("/api/v1/terms?model_only=true", upload).then((r) => r.json());
  const rulesReading = compareRules
    ? api("/api/v1/terms", upload).then((r) => r.json()).then((data) => ({ data }), (error) => ({ error }))
    : null;
  let data;
  try {
    data = await modelReading;
    if (!isCurrent()) return;
    state.terms = data.terms;
    renderTerms(data.terms, data.model_usage);
    $("step2").hidden = false;
  } catch (e) {
    if (isCurrent()) showError(e.message, e.problems);
    return;
  } finally {
    if (isCurrent()) busy($("readBtn"), $("readStatus"), "");
  }
  if (!rulesReading) return;
  $("comparisonStatus").textContent = "Comparing with deterministic parsing…";
  try {
    const rules = await rulesReading;
    if (!isCurrent()) return;
    if (rules.error) throw rules.error;
    const response = await api("/api/v1/terms/compare", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ model: data.terms, rules: rules.data.terms }),
    });
    const comparison = await response.json();
    if (!isCurrent()) return;
    renderTerms(data.terms, data.model_usage, comparison);
    $("comparisonStatus").textContent = "Comparison complete. Fee agreement checks the extracted value or range.";
  } catch (e) {
    if (isCurrent()) $("comparisonStatus").textContent = `Comparison unavailable: ${e.message}`;
  }
});

function table(node, headers, rows, numeric = []) {
  node.replaceChildren(
    el("thead", {}, el("tr", {}, ...headers.map((h, i) => el("th", { class: numeric.includes(i) ? "num" : "" }, h)))),
    el("tbody", {}, ...rows),
  );
}

function renderTerms(t, usage, comparison = {}) {
  $("termsOut").hidden = false;
  const v = t.valuation;
  $("termsHead").textContent = [
    t.fund_name_en, t.currency && `currency ${t.currency}`, t.initial_unit_price && `unit price ${t.initial_unit_price}`,
    t.day_count && `day count ${t.day_count}`,
    v && `valued ${label(v.frequency)}: ${v.occurrence} ${v.weekday} of months ${v.months.join(" and ")}`,
  ].filter(Boolean).join("  |  ");

  const property = t.fees.find(f => f.key === "property_management_fee" && f.basis === "rental_income" && f.minimum_sar != null);
  $("propertyNote").textContent = property
    ? `Property management from the Terms: higher of ${property.value}% of net rent and SAR ${money(property.minimum_sar)}.`
    : "Property management fallback: 7% of rent or SAR 300,000, whichever is higher. Verify the case assumption before approval.";
  prepareTerms(t, comparison);
  document.querySelector(".rail").hidden = $("brief").hidden = false;
  const w = t.worked_example;
  $("exampleBox").hidden = !w;
  if (w) {
    $("exampleBox").textContent = `The document's own example (pp. ${w.evidence[0].page}-${w.evidence[0].page + 1}): assets ${money(w.total_assets)}, `
      + `management fee ${money(w.management_fee)} (${w.management_fee_rate_percent}%), other fees ${money(w.other_fees)} `
      + `(${w.other_fees_rate_percent}%), NAV ${money(w.nav)}${w.arithmetic_consistent ? ", and it adds up." : ", but it does NOT add up."}`;
  }
  const items = [...t.warnings, ...t.not_parsed, ...(comparison.warnings || [])];
  $("needsPerson").hidden = items.length === 0;
  $("reviewCount").textContent = "Review notes (" + items.length + ")";
  $("warnings").replaceChildren(...items.map((x) => el("li", { dir: "auto" }, x)));
  $("usage").textContent = usage ? `Model used: ${usage.model}, ${usage.input_tokens} tokens in, ${usage.output_tokens} out.` : "";
}

$("saveTerms").addEventListener("click", () => {
  const link = el("a", { href: URL.createObjectURL(new Blob([JSON.stringify(state.terms, null, 2)], { type: "application/json" })), download: "terms.json" });
  link.click();
  URL.revokeObjectURL(link.href);
});

// ---------------------------------------------------------------- step 2: fund data and assumptions
const FUND_FIELDS = [
  ["name", "Fund name", "text", ""],
  ["fund_size", "Fund size (SAR)", "number", "Raised on the start date"],
  ["unit_price", "Unit price (SAR)", "number", "Units = size ÷ price"],
  ["property_value", "Investment property (SAR)", "number", "Held at cost"],
  ["property_yield_pct", "Rental yield (% a year)", "number", "Rent accrues daily"],
  ["cash", "Cash (SAR)", "number", "Property + cash must equal the fund size"],
  ["start", "Start date", "date", ""],
  ["end", "End date", "date", "Within one calendar year"],
];

function field(id, text, type, help, value) {
  const input = el("input", { id, type, ...(type === "number" ? { step: "any" } : {}) });
  input.value = value;
  return el("div", { class: "field" }, el("label", { for: id }, text), input, help ? el("small", {}, help) : "");
}
function toggle(id, text, help, checked) {
  const input = el("input", { id, type: "checkbox" });
  input.checked = checked;
  return el("div", { class: "field inline" }, input, el("label", { for: id }, text), el("small", {}, help));
}
function select(id, text, help, options, value) {
  const s = el("select", { id }, ...options.map(([v, t]) => el("option", { value: v }, t)));
  s.value = value;
  return el("div", { class: "field" }, el("label", { for: id }, text), s, el("small", {}, help));
}

function buildForms(d) {
  $("fundForm").replaceChildren(...FUND_FIELDS.map(([k, t, type, help]) => field("f_" + k, t, type, help, d.fund[k])));
  const a = d.assumptions;
  $("assumptionForm").replaceChildren(
    select("a_base", "Management and operating expense base", "Both rates use the previous close. Page 9 uses net assets. The illustration on pages 17–18 uses total assets.",
      [["nav", "Net assets (NAV)"], ["total_assets", "Total assets"]], a.management_fee_base),
    select("a_opex", "Operating expenses (0.65%)", "The document's example charges the estimate in full",
      [["estimate_cap", "The 0.65% estimate, in full"], ["known_items_only", "Known items, including property management if selected"]], a.operating_expenses_mode),
    toggle("a_vat", "Charge VAT on fees", "Non-recoverable; the document gives no rate", a.apply_vat),
    field("a_vat_rate", "VAT rate (%)", "number", "Not in the document", a.vat_rate_pct),
    toggle("a_spv", "Charge the SAR 50,000 set-up cost", "One-time, on the start date", a.include_spv_setup),
    toggle("a_pm", "Include the property-management fee", "Higher of the rent percentage and the minimum. Included in the full estimate, charged separately in itemised mode.", a.include_property_management),
  );
}

let revision = 0;
$("step2").addEventListener("input", () => {
  revision++;
  $("estimateNote").hidden = $("a_opex").value !== "estimate_cap";
  if (state.request || !$("step3").hidden || $("computeBtn").disabled) {
    state.request = null;
    $("resultsLink").hidden = $("workbook").hidden = true;
    state.invoices = null;
    for (const id of ["step3", "step4", "invoiceOut"]) $(id).hidden = true;
    $("inputNotice").textContent = "Inputs changed. Compute NAV again before downloading.";
  }
});

function buildRequest() {
  const value = (id) => $(id).value;
  const fund = {};
  for (const [k] of FUND_FIELDS) fund[k] = value("f_" + k);
  return {
    terms: state.terms,
    fund,
    assumptions: {
      row_edits:structuredClone(approvedFees),
      management_fee_base: value("a_base"), operating_expenses_mode: value("a_opex"),
      apply_vat: $("a_vat").checked, vat_rate_pct: value("a_vat_rate"),
      include_spv_setup: $("a_spv").checked, include_property_management: $("a_pm").checked,
      approved_model_fees: $("approveModelFees").checked
        ? [...new Set(state.terms.fees.map((fee) => fee.key))]
        : [],
    },
  };
}

// ---------------------------------------------------------------- step 3: compute and download
$("computeBtn").addEventListener("click", async () => {
  clearError();
  if (!state.terms || !state.defaults) return;
  if (Object.keys(approvedFees).length && !Object.hasOwn(state.defaults.assumptions,"row_edits")) return showError("Restart the project server and reload this page to calculate using row edits.");
  if (draftFees) return showError("Apply or cancel your fee edits before calculating NAV.");
  if (!$("approveModelFees").checked) return showError("Review and approve the extracted fees before calculating NAV.");
  const version = revision;
  const request = buildRequest();
  if (state.invoices) request.invoices = state.invoices;
  busy($("computeBtn"), $("computeStatus"), "Computing…");
  try {
    const result = await (await api("/api/v1/nav", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(request) })).json();
    if (state.terms !== request.terms || revision !== version) return;
    $("inputNotice").textContent = "";
    state.request = request;
    renderResult(result, request.terms);
    $("step3").hidden = false;
    $("step4").hidden = false;
    $("step3").scrollIntoView({ behavior: "smooth", block: "start" });
  } catch (e) { if (state.terms === request.terms) showError(e.message, e.problems); }
  finally { busy($("computeBtn"), $("computeStatus"), ""); }
});

function renderResult(r, terms) {
  drawNav(r);
  $("resultsLink").hidden = $("workbook").hidden = false;
  const pill = $("checks");
  const failed = r.checks.filter((c) => !c.ok);
  pill.className = "pill " + (failed.length ? "bad" : "ok");
  pill.textContent = failed.length ? `${failed.length} of ${r.checks.length} checks failed` : `All ${r.checks.length} checks pass`;

  table($("periodTable"), ["Period", "From", "To", "Days", "Rental income", "Fees", "VAT", "Net income"],
    [...r.periods.map((p, i) => el("tr", {}, el("td", {}, String(i + 1)), el("td", {}, p.start), el("td", {}, p.end), el("td", { class: "num" }, String(p.days)),
      el("td", { class: "num" }, money(p.rental_income)),
      el("td", { class: "num" }, money(Object.values(p.expenses).reduce((a, b) => a + Number(b), 0))),
      el("td", { class: "num" }, money(p.vat)), el("td", { class: "num" }, money(p.net_income)))),
     el("tr", { class: "total" }, el("td", {}, "Year"), el("td", {}), el("td", {}), el("td", { class: "num" }, String(r.periods.reduce((a, p) => a + p.days, 0))),
       el("td", { class: "num" }, money(r.year.rental_income)),
       el("td", { class: "num" }, money(Number(r.year.rental_income) - Number(r.year.net_income) - Number(r.year.vat))),
       el("td", { class: "num" }, money(r.year.vat)), el("td", { class: "num" }, money(r.year.net_income)))],
    [3, 4, 5, 6, 7]);

  const rows = [];
  r.periods.forEach((p, i) => {
    rows.push(el("tr", { class: "total" }, el("td", { colspan: "5" }, `Period ${i + 1}: ${p.start} to ${p.end}`)));
    r.fee_rows.filter((x) => x.period === i).forEach((x) => rows.push(el("tr", { class: x.memo ? "sub" : "" },
      el("td", {}, (x.memo ? "   inside the estimate: " : "") + x.label),
      el("td", { class: "num" }, x.average_base ? money(x.average_base) : ""),
      el("td", { class: "num" }, money(x.accrued)), el("td", { class: "num" }, money(x.vat)), el("td", { class: "num" }, x.memo ? "" : money(x.total)))));
  });
  table($("feeRows"), ["Fee", "Average base", "Fee", "VAT", "Total"], rows, [1, 2, 3, 4]);

  const estimate = r.fee_rows.find((fee) => fee.key === "operating_expenses");
  $("operatingDetails").hidden = !estimate;
  $("operatingDetails").closest("details").hidden = !estimate;
  if (estimate) {
    const rate = terms.fees.find((fee) => fee.key === "operating_expenses").value;
    $("operatingDetailsTitle").textContent = `Details within the ${rate}% operating expense estimate`;
    const fixedKeys = ["custody_fee", "audit_fee", "board_remuneration", "regulatory_fee", "tadawul_fee"];
    const items = fixedKeys.flatMap((key) => {
      const fee = terms.fees.find((f) => f.key === key && f.kind === "fixed_amount" && f.period === "per_year");
      return fee ? [el("tr", {}, el("td", {}, fee.name_en), el("td", { class: "num" }, money(fee.value)),
        el("td", {}, fee.evidence.map((ref) => `p. ${ref.page}`).join(", ")))] : [];
    });
    const property = r.fee_rows.filter((fee) => fee.key === "property_management_fee" && fee.memo);
    if (property.length) items.push(el("tr", {}, el("td", {}, property[0].label),
      el("td", { class: "num" }, money(property.reduce((sum, fee) => sum + Number(fee.accrued), 0))),
      el("td", {}, property[0].source)));
    table($("operatingDetailsTable"), ["Item", "Listed annual amount or period total (SAR)", "Source"], items, [1]);
  }
}

$("downloadBtn").addEventListener("click", async () => {
  clearError();
  const snapshot = state.request;
  if (!snapshot) return showError("Compute NAV again before downloading.");
  busy($("downloadBtn"), $("downloadStatus"), "Calculating and building the workbook… this may take a few minutes.");
  try {
    const blob = await (await api("/api/v1/workbook", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(state.request) })).blob();
    if (snapshot !== state.request) return showError("Inputs changed. Download the new calculation instead.");
    const link = el("a", { href: URL.createObjectURL(blob), download: "NAV_workbook.xlsx" });
    link.click();
    URL.revokeObjectURL(link.href);
  } catch (e) { showError(e.message, e.problems); }
  finally { busy($("downloadBtn"), $("downloadStatus"), ""); }
});

// ---------------------------------------------------------------- step 4: invoices (optional)
let invoiceFiles = [];

$("invoiceFiles").addEventListener("change", (e) => {
  invoiceFiles = [...e.target.files].map((f) => ({ name: f.name, blob: f }));
  $("invoiceNames").textContent = `${invoiceFiles.length} file(s) chosen`;
  clearInvoiceReview();
});

function clearInvoiceReview() {
  $("invoiceOut").hidden = true;
  state.invoices = null;
  if (state.request) {
    const {invoices, ...request} = state.request;
    state.request = request;
  }
}

$("sampleInvoices").addEventListener("click", loadSamples);

async function loadSamples() {
  clearError();
  const request = state.request;
  $("sampleInvoices").disabled = true;
  try {
    const names = (await (await api("/api/v1/sample-invoices?workspace=true")).json()).invoices;
    const samples = await Promise.all(names.map(async (n) => ({ name: n, blob: await (await api(`/api/v1/sample-invoices/${n}`)).blob() })));
    if (state.request !== request) return;
    clearInvoiceReview();
    invoiceFiles = samples;
    $("invoiceNames").textContent = `${names.length} synthetic sample invoices ready`;
    await readInvoices();
  } catch (e) { showError(e.message); }
  finally { $("sampleInvoices").disabled = false; }
}

$("readInvoices").addEventListener("click", readInvoices);
async function readInvoices() {
  clearError();
  if (!invoiceFiles.length) return showError("Choose invoice PDFs first, or use the synthetic samples.");
  if (!state.request) return showError("Compute the NAV first (step 3): invoices are checked against the fund and its Terms.");
  const request = state.request;

  const files = [...invoiceFiles];
  busy($("readInvoices"), $("invoiceStatus"), "Reading the invoices…");
  try {
    const invoices = [];
    for (const f of files) {
      const form=new FormData();
      form.append("file",f.blob,f.name || "invoice.pdf");
      form.append("terms",JSON.stringify(request.terms));
      const r=await api("/api/v1/invoices",{method:"POST",body:form});
      invoices.push((await r.json()).invoice);
    }
    if (state.request !== request) return;
    const withInvoices = { ...request, invoices };
    const review = await (await api("/api/v1/invoices/review", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(withInvoices) })).json();
    if (state.request !== request) return;
    state.invoices = invoices;
    state.request = withInvoices;
    renderInvoices(review.reviews, files);
  } catch (e) { if (state.request === request) showError(e.message, e.problems); }
  finally { busy($("readInvoices"), $("invoiceStatus"), ""); }
}

function invoiceMatchDetails(review) {
  const invoice=review.invoice;
  const fee=state.request.terms.fees[invoice.matched_row];
  const details=el("details",{},el("summary",{},fee?.name_en || "No fee matches"));
  for (const page of new Set((fee?.evidence || []).map(e=>e.page)))
    details.append(action("p. "+page,"source",()=>openPage(page)));
  details.append(el("small",{class:"originalFee"},invoice.match_reason));
  return details;
}

function renderInvoices(reviews, files) {
  const filters = $("invoiceFilters");
  function applyFilter(status) {
    [...$("invoiceTable").tBodies[0].rows].forEach((row,i)=>{row.hidden = !!status && reviews[i].status !== status});
    $("invoiceEntries").querySelectorAll("details").forEach((item,i)=>{item.hidden = !!status && reviews[i].status !== status});
    [...filters.children].forEach((button)=>button.classList.toggle("sel",button.dataset.status===status));
  }
  filters.replaceChildren(...["",...new Set(reviews.map(r=>r.status))].map(status=>{
    const count = reviews.filter(r=>!status || r.status===status).length;
    const button = action((status || "All")+" · "+count,"",()=>applyFilter(status));
    button.dataset.status=status;
    return button;
  }));
  $("invoiceOut").hidden = false;
  const tagClass = { matches: "agree", differs: "warn", unmatched: "conflict", incomplete: "conflict" };
  const num = (v) => (v == null ? "–" : money(v));
  table($("invoiceTable"), ["#", "Vendor and number", "Read by", "Fee in the Terms", "Billed (net)", "Expected", "Difference", "Check"],
    reviews.map((r, i) => el("tr", {},
      el("td", {}, String(i + 1)),
      el("td", {}, `${r.invoice.vendor || "Vendor not stated"}${r.invoice.number ? " · " + r.invoice.number : ""}`),
      el("td", {}, "MODEL"),
      el("td", {}, invoiceMatchDetails(r)),
      el("td", { class: "num" }, r.invoice.net == null ? "–" : [num(r.invoice.net), r.invoice.currency].filter(Boolean).join(" ")),
      el("td", { class: "num" }, num(r.expected_net)), el("td", { class: "num" }, num(r.variance_net)),
      el("td", {}, el("span", { class: `tag ${tagClass[r.status]}` }, r.status)))), [4, 5, 6]);
  const blocks = reviews.map((r, i) => {
    const details = el("details", {}, el("summary", {}, `#${i + 1} ${r.invoice.vendor || "Vendor not stated"}: ${r.status}`));
    const inv = r.invoice;
    if(files[i]) details.append(action("Open invoice PDF", "link", ()=>{
      const url=URL.createObjectURL(files[i].blob);
      window.open(url,"_blank","noopener");
      setTimeout(()=>URL.revokeObjectURL(url),60000);
    }));
    const period = inv.period_start && inv.period_end ? `${inv.period_start} to ${inv.period_end}` : "Not stated";
    details.append(el("p", { class: "entry-note" },
      `Invoice date: ${inv.date || "Not stated"} · Service period: ${period}`));
    details.append(el("p", { class: "entry-note" },
      `Net: ${num(inv.net)} · VAT: ${num(inv.vat)} · Total: ${num(inv.total)} · Currency: ${inv.currency || "Not stated"}`));
    if (inv.description) details.append(el("p", { dir: "auto" }, inv.description));
    inv.warnings.forEach((warning) => details.append(el("p", { class: "entry-note", dir: "auto" }, warning)));
    r.notes.forEach((n) => details.append(el("p", { class: "entry-note" }, n)));
    if (r.treatment) details.append(el("p", { class: "entry-note" }, r.treatment));
    r.entries.forEach((entry) => {
      details.append(el("h4", {}, entry.title));
      const t = el("table", {});
      table(t, ["Account", "Debit", "Credit"], entry.lines.map((l) => el("tr", {}, el("td", {}, l.account),
        el("td", { class: "num" }, Number(l.debit) ? money(l.debit) : ""), el("td", { class: "num" }, Number(l.credit) ? money(l.credit) : ""))), [1, 2]);
      details.append(el("div", { class: "scroll" }, t));
    });
    return details;
  });
  $("invoiceEntries").replaceChildren(el("h3", {}, "Suggested entries"), ...blocks);
  applyFilter("");
}

initWorkspace();
// ---------------------------------------------------------------- start
(async () => {
  try {
    state.defaults = await (await api("/api/v1/defaults")).json();
    buildForms(state.defaults);
  } catch (e) { showError("The server did not answer: " + e.message); }
})();
