/* Digital Twin configuration and asynchronous evidence reports. */
(() => {
  const $ = id => document.getElementById(id);
  const fields = ["voltage", "current", "power"];
  const units = {voltage:"V", current:"A", power:"W"};
  let configs = {}, sources = [], draft = {}, selected = "", editing = false;
  const node = (tag, text, cls) => {
    const n = document.createElement(tag);
    if (text != null) n.textContent = text;
    if (cls) n.className = cls;
    return n;
  };
  function options(select, values, selectedValue) {
    select.replaceChildren(...values.map(v => new Option(v || "Select device", v)));
    if (values.includes(selectedValue)) select.value = selectedValue;
  }
  function saveEditor() {
    const state = $("profileSelect").value;
    if (!state || !draft[state]) return;
    const p = draft[state];
    for (const metric of fields) for (const bound of ["min","max"]) {
      const input = $(metric+"_"+bound);
      p[metric+"_"+bound] = input.value === "" ? null : Number(input.value);
    }
    p.model_state = $("modelState").value || null;
    p.running = $("runningState").checked;
  }
  function showEditor() {
    const state = $("profileSelect").value, p = draft[state] || {};
    const box = $("profileFields"); box.replaceChildren();
    for (const metric of fields) for (const bound of ["min","max"]) {
      const label = node("label", metric[0].toUpperCase()+metric.slice(1)+" "+bound+" ("+units[metric]+")");
      const input = node("input"); input.type="number"; input.step="any"; input.min="0";
      input.required=true; input.id=metric+"_"+bound; input.value=p[metric+"_"+bound] ?? "";
      label.append(input); box.append(label);
    }
    $("modelState").value=p.model_state || "";
    $("runningState").checked=!!p.running;
  }
  function loadEditor() {
    selected=$("twinSource").value;
    const config=configs[selected];
    draft=structuredClone(config?.profiles || {});
    const names=Object.keys(draft);
    options($("profileSelect"), names, config?.operating_state);
    options($("activeState"), names, config?.operating_state);
    showEditor(); editing=false;
    $("twinMessage").textContent=selected ? "" : "Connect a DC device to configure its profiles.";
  }
  $("twinSource").onchange=loadEditor;
  let previousProfile="";
  $("profileSelect").onfocus=()=>{previousProfile=$("profileSelect").value};
  $("profileSelect").onchange=()=>{
    const next=$("profileSelect").value;
    if(previousProfile) {
      $("profileSelect").value=previousProfile; saveEditor(); $("profileSelect").value=next;
    }
    previousProfile=next; showEditor(); editing=true;
  };
  $("twinForm").oninput=()=>{editing=true};
  $("addProfile").onclick=()=>{
    const name=$("newProfile").value.trim();
    if(!selected) { $("twinMessage").textContent="Connect a DC device first."; return; }
    if(!/^[a-zA-Z_][a-zA-Z0-9_]{0,31}$/.test(name) || Object.hasOwn(draft,name)) {
      $("twinMessage").textContent="Use a unique state name with letters, digits or underscores."; return;
    }
    saveEditor(); draft[name]={running:false,model_state:null};
    const active=$("activeState").value || name;
    options($("profileSelect"),Object.keys(draft),name);
    options($("activeState"),Object.keys(draft),active);
    $("newProfile").value=""; showEditor(); editing=true;
  };
  $("twinForm").onsubmit=async event=>{
    event.preventDefault(); saveEditor();
    if(!selected || !Object.keys(draft).length) return;
    try {
      const response=await fetch("/api/dc-config",{method:"POST",headers:{"Content-Type":"application/json"},
        body:JSON.stringify({device_id:selected,config:{profiles:draft,operating_state:$("activeState").value}})});
      const result=await response.json();
      if(!response.ok) throw Error(result.error || "Save failed");
      configs[selected]=result; editing=false; $("twinMessage").textContent="Profiles saved.";
    } catch(error) { $("twinMessage").textContent=error.message; }
  };
  function renderComparison(readings) {
    const box=$("twinComparison"); box.replaceChildren();
    const last=readings.filter(r=>r.profile==="dc" && r.source===selected).at(-1);
    if(!last) {box.textContent="Waiting for DC readings.";return}
    box.append(node("p",new Date(last.timestamp).toLocaleString()+" · "+last.operating_state));
    const twin=last.analysis?.twin;
    box.append(node("p","Twin: "+(twin?.status || "unconfigured")));
    for(const d of twin?.deviations || [])
      box.append(node("p",d.metric+": "+d.actual.toFixed(3)+" outside "+d.range.join(" – ")));
    const classification=last.analysis?.classification?.kind;
    if(classification) box.append(node("p","Pattern: "+classification.replaceAll("_"," ")));
    const model=last.analysis?.model;
    if(model) box.append(node("p","Model: "+(model.version || "—")+" · "+model.status+
      (model.score==null?"":" · Score "+model.score.toFixed(4))));
  }
  function renderReports(jobs) {
    const box=$("diagnosticReports"); box.replaceChildren();
    if(!jobs.length) {box.append(node("p","No investigations recorded.","sub"));return}
    for(const job of jobs) {
      const item=node("article",null,"metric-card"); item.style.marginBottom="12px";
      item.append(node("h3",job.kind.replaceAll("_"," ")+" · "+job.source));
      item.append(node("p",new Date(job.created_at).toLocaleString()+" · "+job.status,"sub"));
      const r=job.report;
      if(r) {
        for(const e of r.evidence || []) item.append(node("div",e,"sub"));
        for(const d of r.twin?.deviations || [])
          item.append(node("div",d.metric+": "+d.actual.toFixed(3)+" outside "+d.range.join(" – "),"sub"));
        if(r.model) item.append(node("div","Model: "+(r.model.version || "—")+" · "+r.model.status,"sub"));
        item.append(node("p","Historical samples reviewed: "+r.history_count));
        item.append(node("p",r.recommendation));
        item.append(node("small",r.qualification));
      }
      box.append(item);
    }
  }
  async function refresh() {
    try {
      const [viewResponse,readingResponse]=await Promise.all([fetch("/api/dc-views"),fetch("/api/readings")]);
      if(!viewResponse.ok || !readingResponse.ok) return;
      const view=await viewResponse.json(), readings=await readingResponse.json();
      configs=view.configs; sources=[...new Set([...view.sources,...Object.keys(configs)])];
      const choices=sources.length?sources:[""];
      if(JSON.stringify([...$("twinSource").options].map(o=>o.value))!==JSON.stringify(choices)) {
        options($("twinSource"),choices,selected);
        if(!editing) loadEditor();
      }
      renderComparison(readings); renderReports(view.investigations);
    } catch(error) { /* Existing dashboard remains usable during reconnect. */ }
  }
  refresh(); setInterval(refresh,3000);
})();
