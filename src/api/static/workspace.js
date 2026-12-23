"use strict";

let visibleTerms = [];
let expandedTerm = null;
let showAllTerms = false;
let rulesComparison = null;
let pageRequest = 0;

function action(text, className, onClick) {
  const button = el("button", {type: "button", class: className}, text);
  button.addEventListener("click", onClick);
  return button;
}

async function sourceImage(file, term, page, full) {
  const form = new FormData();
  form.append("file", file, "terms.pdf");
  for (const [key, value] of Object.entries({page,
    quote: term?.evidence?.find(e=>e.page===page)?.quote || "", value: term?.value ?? "", full})) form.append(key, String(value));
  const response = await api("/api/v1/source-image", {method: "POST", body: form});
  if (response.status === 204) return null;
  const blob = await response.blob();
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result);
    reader.onerror = reject;
    reader.readAsDataURL(blob);
  });
}

async function openPage(page = 1) {
  if (!state.file) return;
  const serial = ++pageRequest;
  const file = state.file;
  const dialog = $("dialog");
  if (!dialog.open) dialog.showModal();
  $("dt").textContent = "Fund terms · Page " + page;
  $("body").textContent = "Opening source…";
  try {
    const src = await sourceImage(file, null, page, true);
    if (serial !== pageRequest || state.file !== file) return;
    const references = new Set([1, page]);
    for (const entry of visibleTerms) for (const evidence of entry.evidence) references.add(evidence.page);
    for (const evidence of state.terms?.valuation?.evidence || []) references.add(evidence.page);
    const links = el("div", {class:"tools"}, ...[...references].sort((a,b)=>a-b)
      .map(number=>action("p. "+number, "source", ()=>openPage(number))));
    const download = action("Download source PDF", "link", ()=>{
      const url=URL.createObjectURL(file);
      el("a",{href:url,download:file.name || "Terms and Conditions.pdf"}).click();
      setTimeout(()=>URL.revokeObjectURL(url),30000);
    });
    $("body").replaceChildren(links, download, el("img", {src, class: "pagepic", alt: "Original PDF page " + page}));
  } catch (error) {
    if (serial === pageRequest) $("body").textContent = error.message;
  }
}

function inlineSource(term, close) {
  const file = state.file;
  const title = el("strong");
  const pages = el("nav", {"aria-label":"Source pages"});
  const paper = el("div", {class:"inlinePaper", tabindex:"0", "aria-label":"Full document page"});
  const dismiss = action("×","link",close);
  dismiss.setAttribute("aria-label","Close source");
  const download = action("Download full PDF","inlineDownload",()=>{
    const url = URL.createObjectURL(file);
    el("a",{href:url,download:file.name || "Terms and Conditions.pdf"}).click();
    setTimeout(()=>URL.revokeObjectURL(url),30000);
  });
  const viewer = el("section",{class:"inlineSource"},el("div",{class:"pair"},title,el("div",{class:"tools"},download,dismiss)),pages,paper);
  let current;
  async function show(page) {
    current = page;
    title.textContent = "Fund terms · Page "+page;
    paper.textContent = "Opening page…";
    paper.scrollTop = 0;
    for (const button of pages.children) button.setAttribute("aria-current",String(Number(button.dataset.page)===page));
    try {
      const src = await sourceImage(file,term,page,true);
      if (!viewer.isConnected || current!==page) return;
      if (src) paper.replaceChildren(el("img",{src,alt:"Original PDF page "+page}));
      else paper.textContent = "Page unavailable.";
    } catch(error) {
      if (viewer.isConnected && current===page) paper.textContent = error.message;
    }
  }
  const refs = visibleTerms.flatMap(entry=>entry.evidence.map(e=>e.page));
  for (const n of [...new Set([...refs,...(state.terms.valuation?.evidence || []).map(e=>e.page)])].sort((a,b)=>a-b)) {
    const button = action("p. "+n,"source",()=>show(n));
    button.dataset.page=n;
    pages.append(button);
  }
  show(term.evidence[0].page);
  return viewer;
}

function prepareTerms(t, comparison) {
  rulesComparison = comparison.agreement;
  $("workspaceTitle").textContent = t.fund_name_en || "Fund NAV workspace";
  $("readTag").textContent = "Extracted";
  $("recordCount").textContent = (t.fees.length + t.redemption_tiers.length) + " entries = " + t.fees.length + " fee entries + " + t.redemption_tiers.length + " redemption tiers.";
  const v = t.valuation;
  $("valuation").hidden = !v?.evidence?.length;
  if (v?.evidence?.length) {
    $("valuation").textContent = "Valuation rule · p. " + v.evidence[0].page;
    $("valuation").onclick = () => openPage(v.evidence[0].page);
    $("valuation").title = label(v.if_not_business_day);
  }
  const metadata = [["Currency", t.currency], ["Initial unit price", t.initial_unit_price], ["Day count", t.day_count],
    ["Valuation", v && (v.weekday === "unknown" ? v.occurrence : [v.occurrence, v.weekday, "·", v.months.map(n => new Date(2026,n-1,1).toLocaleString("en",{month:"short"})).join(" & ")].join(" "))]];
  $("termsHead").replaceChildren(...metadata.map(([name,value]) => el("div", {}, el("small",{},name),el("b",{},value || "Unknown"))));
  const first = ["management_fee","operating_expenses","custody_fee","audit_fee","board_remuneration"].map(key => t.fees.find(f=>f.key===key)).filter(Boolean);
  visibleTerms = [...first,...t.fees.filter(f=>!first.includes(f)),...t.redemption_tiers.map((r,i)=>({...r,tierIndex:i,key:"redemption",name_en:r.label,kind:"percent",value:r.percent,basis:"redeemed units NAV",payment_terms:"On redemption"}))];
  const previous = $("pageFilter").value;
  const pages = [...new Set(visibleTerms.flatMap(f=>f.evidence.map(e=>e.page)))].sort((a,b)=>a-b);
  $("pageFilter").replaceChildren(el("option",{value:""},"All pages"),...pages.map(n=>el("option",{value:n},n)));
  if (pages.includes(Number(previous))) $("pageFilter").value=previous;
  renderTermList();
}

const emptyFeeEdits = () => ({});
const basisMenu = ["Net assets","Total assets","Subscription amount","Redeemed units NAV","Purchase price","Sale price","Rental income","Not specified"];
const fixedMenu = ["Per year","One time","Per event","Not specified"];
const paymentMenu = ["On valuation dates","Quarter-end","Year-end","At subscription","On redemption","Per contract","Not specified"];
function rowId(f) {
  return f.tierIndex === undefined ? "fee:"+state.terms.fees.indexOf(f) : "tier:"+f.tierIndex;
}
let approvedFees = emptyFeeEdits();
let draftFees = null;

function setFeeEditor(draft) {
  draftFees = draft;
  $("editFees").hidden = !!draft;
  $("editFees").setAttribute("aria-pressed", String(!!draft));
  $("saveFees").hidden = $("cancelFees").hidden = !draft;
}

function feeControl(f, field, original, choices) {
  const id = rowId(f);
  const props = {"aria-label":f.name_en+" "+field};
  const control = choices ? el("select",props,...[...new Set([original,...choices])].map(v=>el("option",{value:v},v))) :
    el("input",{...props,type:"number",min:0,step:"any",required:""});
  if (!choices && f.kind!=="fixed_amount") control.max="100";
  control.value=draftFees[id]?.[field] ?? original;
  control.oninput=()=>{
    const edit = draftFees[id] ||= {};
    if (control.value === String(original)) delete edit[field];
    else edit[field]=control.value;
    if (!Object.keys(edit).length) delete draftFees[id];
  };
  return control;
}

function renderTermList() {
  const query = $("search").value.trim().toLowerCase();
  const page = $("pageFilter").value;
  const filtered = visibleTerms.filter(f=>(!page || f.evidence.some(e=>String(e.page)===page)) &&
    (!query || [f.name_en,f.name_ar,f.value,f.basis,f.payment_terms,...f.evidence.map(e=>e.quote)].join(" ").toLowerCase().includes(query)));
  const subset = showAllTerms || query || page ? filtered : filtered.slice(0,5);
  $("expand").textContent = showAllTerms ? "Show fewer entries ↑" : "Show all " + visibleTerms.length + " entries ↓";
  $("expand").hidden = !!query || !!page || visibleTerms.length<=5;
  $("extra").hidden = $("compareNote").hidden = !rulesComparison;
  const body = $("feeBody");
  body.replaceChildren();
  for (const f of subset) {
    const ref=f.evidence[0], opened=expandedTerm===f;
    const toggle=()=>{expandedTerm=opened?null:f;renderTermList()};
    const name=action((opened?"⌄  ":"›  ")+f.name_en,"rowBtn",toggle);
    name.setAttribute("aria-expanded", String(opened));
    const value=f.kind==="fixed_amount"?"SAR "+money(f.value):f.value+(f.value_max==null?"":"–"+f.value_max)+"%";
    const basis=label(f.basis==="none"?f.period:f.basis)+(f.minimum_sar?" · SAR "+money(f.minimum_sar)+" minimum":"");
    const interval=f.paid_frequency && !["unknown","on_event"].includes(f.paid_frequency)?label(f.paid_frequency):"";
    const payment=[interval,f.payment_terms].filter(Boolean).join(" · ") || "Not specified";
    const cells=[name,value,basis,payment,ref?action("p. "+ref.page,"source",toggle):"—",el("span",{class:"tag teal"},"MODEL")];
    const edit = approvedFees[rowId(f)] || {};
    const unit = f.kind==="fixed_amount"?" SAR":"%";
    const upper = edit.maximum ?? f.value_max;
    if (draftFees) {
      const rates = el("label",{class:"feeRate"},feeControl(f,"amount",f.value));
      if (f.value_max!=null) rates.append(" – ",feeControl(f,"maximum",f.value_max));
      rates.append(unit);
      cells[1]=rates;
      cells[2]=feeControl(f,"basis",basis,f.kind==="fixed_amount"?fixedMenu:basisMenu);
      cells[3]=feeControl(f,"payment",payment,paymentMenu);
    } else {
      if (edit.amount!==undefined || edit.maximum!==undefined) cells[1]=(edit.amount ?? f.value)+(upper==null?"":"–"+upper)+unit;
      cells[2]=edit.basis ?? basis;
      cells[3]=edit.payment ?? payment;
    }
    [value,basis,payment].forEach((original,i)=>{
      if (draftFees || (i===0 ? edit.amount!==undefined || edit.maximum!==undefined : Object.hasOwn(edit,["","basis","payment"][i])))
        cells[i+1]=el("div",{},cells[i+1],el("small",{class:"originalFee"},"Model: "+original));
    });
    if(rulesComparison) cells.push(label(rulesComparison[f.key==="redemption"?"redemption_tiers":f.key] || "—"));
    const row=el("tr",{class:"entry"+(opened?" opened":"")},...cells.map((c,i)=>el("td",{class:i===1?"num":""},c)));
    row.onclick=e=>{if(!e.target.closest("button,input,select,label"))toggle()};
    body.append(row);
    if(opened && ref) {
      body.append(el("tr",{class:"evidence"},el("td",{colspan:cells.length},inlineSource(f,toggle))));
    }
  }
  if(!subset.length) body.append(el("tr",{},el("td",{colspan:7},"No matching entries")));
}

function drawNav(r) {
  const last=r.snapshots.at(-1);
  $("unit").textContent=Number(last.nav_per_unit).toFixed(4)+" SAR";
  $("assets").textContent=money(last.nav);
  $("income").textContent=money(r.year.net_income);
  $("unitsOutstanding").textContent=money(last.units || state.request.fund.fund_size/state.request.fund.unit_price);
  $("navDate").textContent="NAV PER UNIT · "+last.day;
  const series=[["Start",Number(state.request.fund.unit_price)],...r.snapshots.map(s=>[s.day.slice(5),Number(s.nav_per_unit)])];
  const lo=Math.min(...series.map(a=>a[1]))*.95,hi=Math.max(...series.map(a=>a[1]));
  $("chart").replaceChildren(...series.map(([date,value])=>{
    const bar=el("i");bar.style.height=Math.max(2,125*(value-lo)/(hi-lo||1))+"px";
    return el("div",{class:"bar"},el("b",{},value.toFixed(4)),bar,el("small",{},date));
  }));
}

function initWorkspace() {
  $("editFees").onclick=()=>{setFeeEditor(structuredClone(approvedFees));renderTermList()};
  $("cancelFees").onclick=()=>{setFeeEditor(null);renderTermList()};
  $("saveFees").onclick=()=>{
    for (const f of visibleTerms) {
      const edit=draftFees[rowId(f)];
      if (!edit) continue;
      const bounds=[edit.amount ?? f.value,edit.maximum ?? f.value_max].filter(v=>v!=null);
      if (bounds.some(v=>v==="" || !Number.isFinite(Number(v)) || Number(v)<0 || (f.kind!=="fixed_amount" && Number(v)>100)) ||
          (bounds.length===2 && Number(bounds[0])>Number(bounds[1])))
        return showError("Check the amount or range for "+f.name_en+".");
    }
    approvedFees=draftFees;
    setFeeEditor(null);
    renderTermList();
    $("step2").dispatchEvent(new Event("input"));
  };
  $("dialogClose").onclick=()=>$("dialog").close();
  $("sourceBtn").onclick=()=>openPage();
  $("expand").onclick=()=>{showAllTerms=!showAllTerms;renderTermList()};
  $("search").oninput=$("pageFilter").onchange=renderTermList;
  $("brief").onclick=async e=>{
    e.preventDefault();
    const terms=state.terms;
    if (!terms) return;
    try {
      const blob=await (await api("/api/v1/operational-summary",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(terms)})).blob();
      const url=URL.createObjectURL(blob);
      el("a",{href:url,download:"Operational Summary.pdf"}).click();
      setTimeout(()=>URL.revokeObjectURL(url),30000);
    } catch(error) { showError(error.message); }
  };
  $("workbook").onclick=e=>{e.preventDefault();$("downloadBtn").click()};
  const observer=new IntersectionObserver(entries=>{
    for(const entry of entries.filter(e=>e.isIntersecting))
      document.querySelectorAll("nav a").forEach(a=>a.classList.toggle("active",a.hash==="#"+entry.target.id));
  },{rootMargin:"-5% 0px -65% 0px"});
  document.querySelectorAll("main section[id]").forEach(section=>observer.observe(section));
}
