"use strict";
const $ = selector => document.querySelector(selector);
const esc = text => String(text ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"})[c]);
const Flow = window.InterviewFlow;
const clone = value => JSON.parse(JSON.stringify(value));
const same = (a,b) => JSON.stringify(a) === JSON.stringify(b);
let state=null, activeStep=0, loadedId=null, submitting=false, composing=false, advanceHandler=null;
let drafts={}, draftRevision=0, draftVersion=0, savedVersion=0, draftTimer, saving=null, saveError="";
let failedChatMessage=null, postingOptions=null, competencyOptions=null;
let successTraceSequence=0;
const answerHints=new Map();
const checkLabels={grounding:"주장별 근거",causality:"원인과 조치의 연결",correct_solution:"올바른 해법",alternatives:"대안 인정 조건",trap_discrimination:"함정의 실패 조건",verification:"검증 방법"};
const checkStatus={pass:"대조 충족",fail:"수정 필요",needs_information:"추가 확인 필요"};
const incidentFields={title:"사례 제목",symptom:"증상과 발생 조건",root_cause:"확인된 원인",naive_fix:"처음 시도한 대응",why_naive_fails:"해결되지 않은 이유",key_insight:"핵심 단서",deep_structure:"일반화한 원리",accepted_fixes:"인정할 해결 방법 · 한 줄에 하나씩",notes:"맥락과 한계"};
const scopeQuestions = [
  {field: "expected_outcome_90_days", label: "90일 내 기대 성과", replies: [
    "핵심 업무 한 건을 독립적으로 마무리하고 인수인계 문서를 남깁니다.",
    "반복 이슈 한 건의 원인과 대응 기준을 정리해 팀이 사용할 점검표를 만듭니다.",
    "업무 개선 항목 한 건을 적용하고 결과를 적용 전과 같은 기준으로 비교해 공유합니다.",
  ]},
  {field: "decision_situation", label: "판단이 갈린 상황과 기준", replies: [
    "업무 요청이 몰렸을 때, 처리할 항목을 줄일지 일정을 조정할지 판단했습니다. 마감과 영향 범위를 기준으로 삼았습니다.",
    "문제의 원인이 아직 불확실할 때, 임시 조치부터 할지 추가로 조사할지 판단했습니다. 영향과 조치를 되돌릴 수 있는지를 기준으로 삼았습니다.",
    "새 기능과 기존 업무 개선을 동시에 진행하기 어려워 한쪽을 먼저 선택했습니다. 필요한 인력과 기대 효과를 기준으로 삼았습니다.",
  ]},
];
const incidentReplies = {
  symptom: [
    "[…] 작업을 하는 동안 […] 증상이 나타났습니다.",
    "정상일 때는 […]였지만, 문제가 발생한 때는 […]였습니다.",
    "[…] 지표나 기록에서 […] 변화가 처음 확인됐습니다.",
  ],
  root_cause: [
    "[…] 자료를 확인해 원인이 […]임을 확인했습니다.",
    "[…] 조건에서 재현해 […]가 증상을 일으킨다는 것을 확인했습니다.",
    "정상 사례와 문제가 생긴 사례를 비교했더니 […] 차이가 원인이었습니다.",
  ],
  accepted_fixes: [
    "[…] 조치를 적용했고, 이후 […] 결과를 확인했습니다.",
    "처음에는 […]로 대응하고, 이어서 […]를 적용했습니다. 결과는 […]였습니다.",
    "조치 전후 같은 조건을 비교했고, […] 변화가 확인됐습니다.",
  ],
  naive_fix: [
    "증상만 보면 우선 […]부터 하는 대응을 떠올리기 쉽습니다.",
    "일반적으로 유사한 문제에서는 […] 조치를 먼저 검토합니다.",
    "팀에서 초기에 검토한 대응은 […]였습니다.",
  ],
  why_naive_fails: [
    "그 대응은 […] 증상을 줄이지만 원인인 […]에는 영향이 없습니다.",
    "[…] 조건에서는 그 대응을 적용해도 […] 문제가 반복됩니다.",
    "그 대응을 적용하면 […] 부작용이 생겨 상황이 더 나빠질 수 있습니다.",
  ],
  conditions: [
    "[…] 작업 직후에만 같은 문제가 발생했습니다.",
    "[…] 조건에서는 문제가 발생했고, […] 조건에서는 재현되지 않았습니다.",
    "정확한 규모는 확인하지 못했지만, […] 상황에서 문제가 반복됐습니다.",
  ],
  general: [
    "직접 관찰한 내용은 […]입니다.",
    "[…] 자료에서 […] 사실을 확인했습니다.",
    "확인된 범위는 […]이고, […]는 추가 확인이 필요합니다.",
  ],
};
const successFields=[["reproduction","재현 조건","어떤 조건에서 문제가 다시 발생하나요?"],["expected_result","기대 결과","해결되면 어떤 결과가 나와야 하나요?"],["invariants","반드시 지켜야 할 조건","데이터 일관성·기존 기능 등 지켜야 할 조건"],["verification","검증 방법","저장 결과 대조·테스트 등 성공을 확인할 방법"],["alternatives","인정할 수 있는 대안","다른 방법을 인정할 조건. 미확인이라면 비워 두세요."]];
async function api(method,url,body) {
  const response=await fetch(url,{method,headers:body ? {"Content-Type":"application/json"} : {},body:body ? JSON.stringify(body) : undefined});
  const data=await response.json();
  if(!response.ok) throw Error(data.error?.message || `요청을 처리하지 못했습니다 (HTTP ${response.status}).`);
  return data;
}
const path=(suffix="")=>`/interviews/${encodeURIComponent(state.interview_id)}${suffix}`;
function postingText(text="") {
  const lines=text.split("\n").filter(line=>line.trim());
  if(!lines.length || !lines.every(line=>/^\[(duties|required|preferred)\]\s*/.test(line))) return text;
  return [["duties","담당 업무"],["required","자격 요건"],["preferred","우대 사항"]].map(([key,label])=>{
    const entries=lines.filter(line=>line.startsWith(`[${key}]`)).map(line=>`- ${line.replace(/^\[[^\]]+\]\s*/,"")}`);
    return entries.length ? `${label}\n${entries.join("\n")}` : "";
  }).filter(Boolean).join("\n\n");
}
function defaults(step) {
  const spec=state.spec, trap=state.trap_answers || {};
  if(step===3 && !state.trap_answers && group(step)) return clone(group(step).applied);
  if(step===4 && !state.success_answers && group(step)) return clone(group(step).applied);
  if(step===5 && !state.incident_draft && group(step)) return clone(group(step).applied);
  if(step===7 && !spec && group(step)) return clone(group(step).applied);
  if(step===0) return Object.fromEntries(["purpose","responsibilities","requirements"].map((key,i)=>[key,state.brief?.[i] || ""]));
  if(step===1) return {jd:postingText(state.jd_text || ""),sub:state.suggestion?.sub_candidates?.[0]?.id || group(1)?.applied.sub || "",industry:state.suggestion?.industry_candidates?.[0]?.id || group(1)?.applied.industry || "",reviewer:group(1)?.applied.reviewer || ""};
  if(step===2) return {reply:"","case-story":(state.incident_messages || []).filter(m=>m.role==="user").map(m=>m.text).join("\n\n") || Object.values(state.project || {}).filter(Boolean).join("\n\n")};
  if(step===3) return {"trap-attempt":trap.attempted_fix || "","trap-result":trap.observed_result || "","trap-reason":trap.why_failed || "","trap-unknown":!!trap.unknown};
  if(step===4) return {...Object.fromEntries(successFields.map(([key])=>[`success:${key}`,state.success_answers?.[key] || ""])),...Object.fromEntries([...(state.answer_clarifications || []),...(state.answer_questions || [])].map(q=>[`clarification:${q.question_id}`,q.answer || ""]))};
  if(step===5) return {...Object.fromEntries((state.incident_draft?.known_incident_cases || []).flatMap(c=>[[`case-text:${c.case_id}`,c.interview_text],[`case-answer:${c.case_id}`,c.answer_text || ""]])),...Object.fromEntries(Object.keys(incidentFields).map(key=>[`incident:${key}`,Array.isArray(state.incident_draft?.[key]) ? state.incident_draft[key].join("\n") : state.incident_draft?.[key] || ""]))};
  if(step===6) return {template_id:state.template_id || competencyOptions?.default_template_id || "",competencies:state.competency_ids?.length ? state.competency_ids : group(6)?.applied.competencies?.length ? group(6).applied.competencies : competencyOptions?.suggested_ids || []};
  if(step===7) return Object.fromEntries((spec?.targeted_questions || []).flatMap(q=>[[`question:${q.question_id}`,q.question],[`answer:${q.question_id}`,q.answer || ""]]));
  return {approver:"","approval-ack":false};
}
const group=(step=activeStep)=>drafts[String(step+1)];
const values=(step=activeStep)=>group(step)?.values || {};
function ingest(next) {
  const first=loadedId!==next.interview_id;
  state=next;
  if(first) {
    loadedId=next.interview_id; drafts=clone(next.ui_drafts || {}); draftRevision=next.draft_revision || 0;
    draftVersion=0; savedVersion=0; saveError=""; competencyOptions=null;
    const requested=Number(new URLSearchParams(location.search).get("step"));
    activeStep=requested>=1 && requested<=9 ? requested-1 : next.stage==="task_review" && Flow.taskReviewed(next) ? 8 : Flow.stageStep(next.stage);
  }
  const before=JSON.stringify(drafts);
  for(const branch of ["values","applied"]) {
    for(const key of Object.keys(group(7)?.[branch] || {})) {
      if(key.startsWith("rubric:") || key.startsWith("general:")) delete group(7)[branch][key];
    }
  }
  for(let i=0;i<9;i++) drafts[String(i+1)]=state.stage==="approved" ? {values:defaults(i),applied:defaults(i)} : Flow.mergeDraft(group(i),defaults(i));
  for(const key of ["case-reviewer","case-ack"]) {
    delete group(5).values[key];delete group(5).applied[key];
  }
  if(before!==JSON.stringify(drafts) && state.stage!=="approved") draftVersion++;
}
function input(key,label,{rows=4,required=false,placeholder="",type="textarea",maxlength=2000,hint=""}={}) {
  const id=key.replaceAll(":","-");
  const attrs=`id="${esc(id)}" data-draft="${esc(key)}" ${required ? "required" : ""} maxlength="${maxlength}"`;
  return `<label class="field" for="${esc(id)}"><span>${esc(label)}${required ? '<span class="required-mark" aria-hidden="true"> *</span>' : ''}</span>${hint ? `<small>${esc(hint)}</small>` : ""}${type==="textarea" ? `<textarea ${attrs} rows="${rows}" placeholder="${esc(placeholder)}">${esc(values()[key])}</textarea>` : `<input ${attrs} type="${type}" value="${esc(values()[key])}" ${type==="number" ? 'min="1" max="100" step="1"' : ""}>`}</label>`;
}
function checkbox(key,label) { return `<label class="inline-check"><input type="checkbox" id="${esc(key)}" data-draft="${esc(key)}" ${values()[key] ? "checked" : ""}>${esc(label)}</label>`; }
function capture() {
  if(!state || state.stage==="approved") return;
  const before=JSON.stringify(values());
  for(const node of document.querySelectorAll("#content [data-draft]")) values()[node.dataset.draft]=node.type==="checkbox" ? node.checked : node.value;
  if(activeStep===6 && $("#competency-list")) values().competencies=[...document.querySelectorAll('input[name="competency"]:checked')].map(node=>node.value);
  if(before!==JSON.stringify(values())) draftVersion++;
}
function changed(step,filter=()=>true) { return Object.keys(values(step)).some(key=>filter(key) && !same(values(step)[key],group(step)?.applied[key])); }
const caseEdited=()=>changed(5,key=>key.startsWith("case-text:") || key.startsWith("case-answer:") || key.startsWith("incident:"));
function upstreamChange() {
  if(state.stage==="approved") return -1;
  for(let i=0;i<activeStep;i++) {
    if(state.incident_source==="public_fixed" && [2,3,4].includes(i)) continue;
    const edited=i===2 ? changed(i,key=>key==="case-story") : i===5 ? caseEdited() : changed(i);
    if(edited) return i;
  }
  return -1;
}
function updateSaveStatus() {
  $("#save-status").textContent=!state ? "" : state.stage==="approved" ? "승인된 판본 · 읽기 전용" : saveError ? "저장하지 못함" : saving ? "저장 중…" : draftVersion>savedVersion ? "저장 대기 중" : "모든 변경사항 저장됨";
  $("#save-status").className=saveError ? "save-error" : "";
  $("#retry-save").hidden=!saveError;
}
async function flushDrafts() {
  clearTimeout(draftTimer);
  if(!state || state.stage==="approved") return;
  if(saving) await saving;
  while(draftVersion>savedVersion) {
    const version=draftVersion, snapshot=clone(drafts);
    saving=api("PATCH",path("/drafts"),{draft_revision:draftRevision,steps:snapshot});
    updateSaveStatus();
    try { const result=await saving; draftRevision=result.draft_revision; savedVersion=version;
      if(saveError && $("#status").textContent===saveError) $("#status").textContent="";
      saveError=""; }
    catch(error) { saveError=error.message; throw error; }
    finally { saving=null; updateSaveStatus(); }
  }
}
function showError(error) { $("#status").textContent=error.message; }
function updateFooter() {
  if(!state) return;
  const upstream=upstreamChange();
  let reason=upstream>=0 ? `${Flow.steps[upstream].title}에 수정한 내용이 있습니다. 해당 단계에서 다음을 눌러 반영해 주세요.` : Flow.blocker(state,activeStep,values(),activeStep===2 ? changed(2,key=>key==="case-story") : caseEdited());
  $("#step-previous").disabled=submitting || activeStep===0 || !Flow.canVisit(state,Flow.previousIndex(state,activeStep));
  $("#step-next").disabled=submitting || !!reason;
  $("#step-next").textContent=submitting ? "처리 중…" : activeStep===8 ? state.stage==="approved" ? "승인 완료" : "승인하기" : "다음";
  $("#step-hint").textContent=submitting ? "처리가 끝나면 이어서 진행할 수 있습니다." : reason || (activeStep===8 ? "승인하면 평가팀에 전달할 판본이 확정됩니다." : activeStep===6 && !state.spec ? "다음: 선택한 역량으로 과제를 생성합니다." : `다음: ${Flow.steps[Flow.nextIndex(state,activeStep)].title}`);
  document.querySelectorAll("#interview-progress button").forEach(button=>button.disabled=submitting || !Flow.canVisit(state,Number(button.dataset.step)));
}
async function submit(handler,{advance=false,applied=false,message="내용을 반영하고 있습니다…"}={}) {
  if(submitting) return false;
  capture(); submitting=true; const step=activeStep, snapshot=clone(values());
  $("#status").textContent=message; $("#status").className="working";
  document.querySelectorAll("#content input,#content textarea,#content select,#content button").forEach(node=>node.disabled=true);
  updateFooter();
  try {
    await flushDrafts(); await handler();
    if(applied && group(step)) {group(step).applied=snapshot; draftVersion++;}
    ingest(state);
    if(advance) {
      const target=Flow.nextIndex(state,step), serverStep=Flow.stageStep(state.stage);
      activeStep=state.stage==="approved" ? 8 : step===7 ? 8 : Math.min(target,Math.max(step,serverStep));
    }
    $("#status").textContent=""; render(); await flushDrafts(); return true;
  } catch(error) { showError(error); return false; }
  finally { submitting=false; $("#status").className=""; renderControls(); updateSaveStatus(); }
}
function renderControls() {
  document.querySelectorAll("#content input,#content textarea,#content select,#content button").forEach(node=>node.disabled=state?.stage==="approved" && !node.hasAttribute("data-download") && !node.hasAttribute("data-build") && !node.hasAttribute("data-trace-action"));
  syncTrap(); updateFooter();
  syncCaseReview();
}
async function visit(step) {
  if(submitting || !Flow.canVisit(state,step)) return;
  capture();
  try {await flushDrafts();} catch(error) {showError(error); return;}
  activeStep=step; $("#status").textContent=""; render();
  history.replaceState(null,"",`?interview=${encodeURIComponent(state.interview_id)}&step=${step+1}`);
  $("#current-title").focus();
}
function form(html,handler) {
  $("#content").innerHTML=`<form id="step-form" class="stack">${html}</form>`; advanceHandler=handler;
  $("#step-form").addEventListener("submit",event=>{event.preventDefault();runNext();});
}
async function runNext() {
  capture(); updateFooter();
  if($("#step-next").disabled) return;
  if(state.stage==="approved") return visit(Flow.nextIndex(state,activeStep));
  if(await submit(advanceHandler || (async()=>{}),{advance:true,applied:true})) $("#current-title").focus();
}
function centerCurrentStep() {
  const list=$("#interview-progress"), current=list.querySelector('[aria-current="step"]');
  if(current && list.scrollWidth>list.clientWidth) {
    const left=current.getBoundingClientRect().left-list.getBoundingClientRect().left+list.scrollLeft;
    list.scrollLeft=Math.max(0,left-list.clientWidth/2+current.clientWidth/2);
  }
}
function renderChrome() {
  $("#start-panel").hidden=!!state; $("#session-panel").hidden=!state;
  $("#posting-context").textContent=state ? state.title?.startsWith(state.company) ? state.title : `${state.company} · ${state.title}` : "채용 공고 선택";
  $("#progress-count").textContent=state ? `${String(activeStep+1).padStart(2,"0")} / 09` : "09단계";
  const reached=state ? state.stage==="task_review" && Flow.taskReviewed(state) ? 8 : Flow.stageStep(state.stage) : -1;
  $("#interview-progress").innerHTML=Flow.steps.map((step,i)=>`<li class="${i===activeStep && state ? 'current' : state?.incident_source==='public_fixed' && [3,4].includes(i) ? 'skipped' : !changedSafe(i) && (i<reached || state?.stage==='approved') ? 'done' : 'pending'}"><button type="button" data-step="${i}" ${state ? '' : 'disabled'} ${state && i===activeStep ? 'aria-current="step"' : ''}><span class="step-dot">${state?.incident_source==='public_fixed' && [3,4].includes(i) ? '–' : !changedSafe(i) && (i<reached || state?.stage==='approved') ? '✓' : i+1}</span><span>${step.title}<small>${state && i===activeStep ? '현재 단계' : state?.incident_source==='public_fixed' && [3,4].includes(i) ? '해당 없음' : changedSafe(i) ? '수정 중' : i<reached || state?.stage==='approved' ? '완료' : i===reached ? '확인 필요' : '대기'}</small></span></button></li>`).join("");
  $("#current-step").textContent=state ? `STEP ${String(activeStep+1).padStart(2,"0")}` : "시작하기";
  $("#current-title").textContent=state?.stage==="scope_interview" && activeStep===2 ? "과제 범위 좁히기" : state ? Flow.steps[activeStep].title : "어떤 공고의 과제를 준비하나요?";
  $("#step-description").textContent=state?.stage==="scope_interview" && activeStep===2 ? "공고에서 확인한 내용을 바탕으로 평가할 업무와 판단을 정리하세요." : state ? Flow.steps[activeStep].description : "공고를 선택한 뒤 현업 사례를 정리하고, 채용 과제와 기준 답안을 준비합니다.";
  centerCurrentStep();
  updateSaveStatus();
}
const changedSafe=step=>!!group(step) && Flow.dirty(group(step));
function render() {
  if(state) history.replaceState(null,"",`?interview=${encodeURIComponent(state.interview_id)}&step=${activeStep+1}`);
  if(state) history.replaceState(null,"",`?interview=${encodeURIComponent(state.interview_id)}&step=${activeStep+1}`);
  renderChrome(); advanceHandler=null;
  if(!state) return;
  [renderBrief,renderPosting,renderConversation,renderTrap,renderSuccess,renderCaseReview,renderCompetencies,renderTaskReview,renderApproval][activeStep]();
  mountSuccessTrace();
  renderControls();
}
function mountSuccessTrace() {
  const sequence=++successTraceSequence;
  if(!window.InterviewSuccessTrace || state?.incident_source!=="known_problem" || ![5,7,8].includes(activeStep)) return;
  const anchor=activeStep===5 ? $(".review-document") : activeStep===7 ? $(".task-summary") : $(".approval-summary");
  if(!anchor) return;
  const panel=document.createElement("section");panel.id="success-trace";panel.className="success-trace";
  anchor.insertAdjacentElement("afterend",panel);
  const current=()=>sequence===successTraceSequence && panel.isConnected;
  const edited=()=>caseEdited() || upstreamChange()>=0;
  async function load(link=false,refresh=false) {
    if(edited()) {panel.innerHTML=window.InterviewSuccessTrace.stale();return;}
    panel.setAttribute("aria-busy","true");
    panel.innerHTML=`<h3>성공 조건과 검증 근거</h3><p role="status">${link ? "성공 조건을 과제 검사와 연결하고 있습니다…" : "현재 답안의 근거와 실행 기록을 확인하고 있습니다…"}</p>`;
    try {
      const data=await api(link ? "POST" : "GET",path("/success-trace"),link ? {revision:state.revision,refresh} : undefined);
      if(!current()) return;
      if(edited()) {panel.innerHTML=window.InterviewSuccessTrace.stale();return;}
      if(data.revision!==state.revision) throw new Error("다른 화면에서 인터뷰가 변경되었습니다. 작성 중인 내용을 보관한 뒤 인터뷰를 다시 열어 주세요.");
      panel.innerHTML=window.InterviewSuccessTrace.render(data);
      panel.querySelector('[data-trace-refresh]')?.addEventListener("click",()=>load());
      panel.querySelector('[data-trace-link]')?.addEventListener("click",()=>load(true,data.linked));
      if(!link && activeStep===7 && state.stage==="task_review" && data.can_link && !data.linked) await load(true);
    } catch(error) {
      if(!current()) return;
      panel.innerHTML=`<h3>성공 조건과 검증 근거</h3><p class="source-note" role="status">${esc(error.message)}</p><button type="button" class="link-btn" data-trace-action>다시 확인</button>`;
      panel.querySelector("button").addEventListener("click",()=>load(link,refresh));
    } finally {if(current()) panel.removeAttribute("aria-busy");}
  }
  load();
}
function unavailable(text) { $("#content").innerHTML=`<div class="empty-state"><h3>앞 단계의 내용이 필요합니다</h3><p>${esc(text)}</p><p class="source-note">상단에서 원하는 단계를 눌러 입력한 내용을 확인할 수 있습니다.</p></div>`; }
async function revise(target) { state=await api("POST",path("/revise"),{target,note:"이전 단계에서 작성한 내용 반영",revision:state.revision}); }
function renderBrief() {
  form(`${state.posting_id ? '<p class="source-note">선택한 공고에 더할 채용 맥락이 있으면 적어 주세요. 원본 공고는 유지됩니다.</p>' : ''}${input("purpose","채용 목적",{required:!state.posting_id})}${input("responsibilities","담당 업무",{required:!state.posting_id})}${input("requirements","필요 역량",{required:!state.posting_id})}`,async()=>{
    if(changed(0) || !state.jd_text) state=await api("POST",path("/context"),{revision:state.revision,brief:[values().purpose,values().responsibilities,values().requirements]});
  });
}
function renderPosting() {
  const options=(list,selected)=>'<option value="">선택하세요</option>'+list.map(item=>`<option value="${esc(item.id)}" ${item.id===selected ? 'selected' : ''}>${esc(item.label || item.id)}</option>`).join("");
  form(`${input("jd","공고 내용",{rows:14,required:true,maxlength:40000})}${!state.posting_id ? `<div class="form-grid"><label class="field">직군<select id="sub" data-draft="sub" required>${options(postingOptions?.subs || state.suggestion?.sub_candidates || [],values().sub)}</select></label><label class="field">업종<select id="industry" data-draft="industry" required>${options(postingOptions?.industries || state.suggestion?.industry_candidates || [],values().industry)}</select></label></div>${input("reviewer","확인자 이름",{type:"text",required:true,maxlength:200})}` : '<p class="source-note">이번 인터뷰에 사용할 문안입니다. 기존 채용 공고와의 연결은 유지됩니다.</p>'}`,async()=>{
    if(state.posting_id) {if(changed(1)) state=await api("POST",path("/context"),{revision:state.revision,jd_text:values().jd});}
    else {
      if(state.stage==="posting_review" && postingText(state.jd_text)!==values().jd) state=await api("POST",path("/context"),{jd_text:values().jd,revision:state.revision});
      if(state.stage!=="posting_review") state=await api("POST",path("/jd"),{text:values().jd,revision:state.revision});
      state=await api("POST",path("/posting"),{suggestion_id:state.suggestion.suggestion_id,sub:values().sub,industry_id:values().industry,confirmed_by:values().reviewer,revision:state.revision});
    }
  });
  if(!state.posting_id && !postingOptions) {
    const id=state.interview_id;
    api("GET",path("/posting-options")).then(data=>{if(id!==state.interview_id)return;postingOptions=data;if(activeStep===1){$("#sub").innerHTML=options(data.subs,values().sub);$("#industry").innerHTML=options(data.industries,values().industry);}}).catch(showError);
  }
}
async function sendChatMessage(event) {
  event.preventDefault();
  if(submitting) return;
  const input=$("#reply"), chat=$(".chat"), text=input.value.trim();
  if(!text) return;
  if(text.includes("[…]")) {
    showError(new Error("[…]에 실제 내용을 채워 주세요."));
    input.focus();
    return;
  }
  const messageId=failedChatMessage?.text===text ? failedChatMessage.messageId : crypto.randomUUID();
  capture(); const user=document.createElement("div"), assistant=document.createElement("div");
  user.className="bubble user"; user.textContent=text;
  assistant.className="bubble assistant streaming"; assistant.textContent="답변을 살펴보고 있습니다…";
  assistant.setAttribute("aria-busy","true"); chat.append(user,assistant); chat.scrollTop=chat.scrollHeight;
  input.value=""; input.disabled=true; submitting=true; updateFooter();
  document.querySelectorAll("#content button").forEach(button=>button.disabled=true);
  $("#status").textContent="";
  let completed=false, streamStarted=false;
  try {
    await flushDrafts();
    if(state.stage==="project") state=await api("POST",path("/project"),{text:"",revision:state.revision});
    else if(!["scope_interview","incident_interview","incident_review"].includes(state.stage)) await revise("incident");
    const response=await fetch(path("/messages/stream"),{method:"POST",headers:{"Content-Type":"application/json",Accept:"text/event-stream"},body:JSON.stringify({text,revision:state.revision,message_id:messageId})});
    if(!response.ok) {const data=await response.json();throw Error(data.error?.message || `HTTP ${response.status}`);}
    streamStarted=true;
    await readChatEvents(response,(eventName,data)=>{
      if(eventName==="accepted") user.textContent=data.text;
      if(eventName==="assistant") {assistant.textContent=data.text || "답변을 살펴보고 있습니다…";chat.scrollTop=chat.scrollHeight;}
      if(eventName==="error") throw Error(data.message);
      if(eventName==="done") {state=data;completed=true;}
    });
    if(!completed) throw Error("응답 연결이 끊겼습니다. 다시 보내 주세요.");
  } catch(error) {
    if(streamStarted) {
      try {
        const latest=await api("GET",path());
        if([...(latest.messages || []),...(latest.scope_messages || []),...(latest.incident_messages || [])].some(message=>message.message_id===messageId)) {state=latest;completed=true;}
      } catch { /* 연결 복구가 실패하면 동일한 메시지 ID로 재시도한다. */ }
    }
    if(!completed) {
      user.className="bubble user failed";assistant.className="bubble assistant failed";
      assistant.textContent="답변을 받지 못했습니다. 입력한 내용을 다시 보낼 수 있습니다.";
      assistant.removeAttribute("aria-busy"); input.value=text;failedChatMessage={text,messageId};showError(error);
    }
  } finally {
    submitting=false; input.disabled=false;
    if(completed) {
      failedChatMessage=null;values(2).reply="";group(2).applied.reply="";draftVersion++;
      ingest(state);render();
      try {await flushDrafts();} catch(error) {showError(error);}
      $("#reply")?.focus();
    } else {renderControls();input.focus();}
  }
}
function replySuggestions(scopeField) {
  const question = scopeQuestions.find(({field}) => field === scopeField);
  const missing = state.incident_missing || [];
  let topic = missing.length === 1 ? missing[0] : "general";
  if (!missing.length && !(state.incident_messages || []).some(message => message.role === "user")) topic = "symptom";
  const replies = question?.replies || incidentReplies[topic] || incidentReplies.general;
  return `<fieldset class="reply-suggestions">
    <legend>추천 답변</legend>
    ${question ? "" : '<p class="source-note">예시의 […]에 확인한 내용을 넣어 주세요.</p>'}
    <div class="reply-options">${replies.map(reply => `<button type="button" class="btn" data-suggested-reply="${esc(reply)}">${esc(reply)}</button>`).join("")}</div>
    <div class="reply-actions"><button type="button" class="link-btn" data-suggested-reply="">직접 입력</button>
      <button type="button" class="link-btn" data-suggested-reply="미정">아직 미정</button></div>
  </fieldset>`;
}

function answerChecklist(caseMessages) {
  const scopeAnswers = state.scope_answers || {};
  const scopeFields = state.scope_fields || [];
  const caseRows = [];
  let question = "사례 설명";
  for (const message of caseMessages) {
    if (message.role === "assistant") question = message.text;
    else {
      caseRows.push({label: question, answer: message.text, status: "저장됨"});
      question = "사례 추가·정정";
    }
  }
  const rows = scopeQuestions.filter(({field}) => state.posting_context || state.team_context?.[field]).map(({field,label}) => {
    const pending = scopeFields.includes(field);
    const answer = pending ? scopeAnswers[field] : state.team_context?.[field];
    return {label, answer, status: answer ? pending ? "저장됨" : "공고에서 가져옴" : "답변 대기"};
  });
  return `<details class="answer-checklist" open><summary>답변 체크리스트</summary><ul>${[...rows, ...caseRows].map(({label,answer,status}) => {
    const undecided = ["미정","아직 미정"].includes(answer);
    return `<li><strong>${esc(label)}</strong><small>${undecided ? "아직 미정" : status}</small>${answer && !undecided ? `<p>${esc(answer)}</p>` : ""}</li>`;
  }).join("") || '<li>보낸 답변이 여기에 표시됩니다.</li>'}</ul></details>`;
}

function renderConversation() {
  if(state.incident_source==="public_fixed") {
    $("#content").innerHTML=`<p class="source-note">준비된 공개 사례를 선택했습니다. 다음을 눌러 사례 내용과 출처를 확인하세요.</p><button id="write-own-incident" type="button" class="link-btn">직접 경험한 사례 작성하기</button>${state.posting_context ? answerChecklist([]) : ""}`;
    $("#write-own-incident").addEventListener("click",()=>submit(async()=>{state=await api("POST",path("/incident/source"),{source:"known_problem",revision:state.revision});}));
    return;
  }
  const scope = state.stage==="scope_interview";
  const scopeField = scope ? state.scope_fields[Object.keys(state.scope_answers || {}).length] : null;
  const handoff = state.stage==="trap_interview";
  const legacyQuestion="처음에는 어떤 대응을 시도했나요? 결과와 해결되지 않은 이유를 알려주세요. 확인한 실패 시도가 없으면 그렇게 선택해 주세요.";
  const caseMessages=(state.incident_messages || []).filter(m=>m.role!=="assistant" || m.text!==legacyQuestion);
  const messages=scope ? state.scope_messages : caseMessages;
  const reply=handoff ? `${values().reply ? input("reply","작성 중인 답변",{rows:4,maxlength:4000}) : ""}<p class="source-note">다음을 눌러 처음 시도한 대응을 기록해 주세요.</p>` :
    `<form id="chat-form" class="stack">${replySuggestions(scopeField)}${input("reply","답변",{rows:4,required:true,maxlength:4000,placeholder:"기억나는 내용을 편하게 적어 주세요."})}<div class="composer-actions"><span class="source-note">답변을 보내면 필요한 내용을 이어서 질문합니다.</span><button type="submit" class="btn" id="send-reply">보내기 <span aria-hidden="true">↑</span></button></div></form>`;
  const caseStory = `<details class="case-story"><summary>지금까지 작성한 사례 수정</summary>${input("case-story","사례 내용",{rows:10,maxlength:20000,hint:"수정한 내용은 다음을 누르면 사례에 다시 반영됩니다."})}</details>`;
  const jd = state.posting_context && state.jd_text ? `<details><summary>선택한 공고 내용</summary><p class="review-prose">${esc(postingText(state.jd_text))}</p></details>` : "";
  $("#content").innerHTML=`${jd}<div class="conversation-grid"><div class="conversation-main"><div class="conversation-heading"><h3>${scope ? "어떤 업무와 판단을 평가할까요?" : "어떤 문제가 있었나요?"}</h3><span class="subtle">${scope ? "" : Flow.coreReady(state) ? "필수 내용 확인됨" : "사례 정리 중"}</span></div><div class="chat" role="log" aria-label="인터뷰 대화" aria-live="polite" aria-relevant="additions">${messages.length ? messages.map(m=>`<div class="bubble ${esc(m.role)}">${esc(m.text)}</div>`).join("") : '<div class="bubble assistant">팀에서 겪은 문제 한 사례를 알려주세요. 관찰한 증상, 원인을 확인한 방법, 조치와 결과를 설명해 주세요.</div>'}</div>${reply}${scope ? "" : caseStory}</div>${answerChecklist(scope ? [] : caseMessages)}</div>`;
  if($("#reply")) $("#reply").value=values().reply || "";
  const chatForm=$("#chat-form");
  chatForm?.addEventListener("submit",sendChatMessage);
  chatForm?.addEventListener("click",event=>{
    const button=event.target.closest("[data-suggested-reply]");
    if(!button) return;
    const input=$("#reply"), suggestion=button.dataset.suggestedReply;
    if(suggestion) {
      input.value=suggestion;
      input.dispatchEvent(new Event("input",{bubbles:true}));
    }
    input.focus();
    const placeholder=input.value.indexOf("[…]");
    if(suggestion && placeholder!==-1) input.setSelectionRange(placeholder,placeholder+"[…]".length);
  });
  $(".chat").scrollTop=$(".chat").scrollHeight;
  advanceHandler=async()=>{
    if(changed(2,key=>key==="case-story")) state=await api("POST",path("/project"),{text:values()["case-story"],revision:state.revision});
  };
  if(!scope) sourceChoices();
}
function sourceChoices() {
  const box=document.createElement("div");box.className="incident-alternative";
  box.innerHTML='<span>직접 설명할 사례가 없다면</span> <button type="button" class="link-btn" id="choose-public">준비된 사례 보기 <span aria-hidden="true">→</span></button>';
  $("#content").append(box);
  $("#choose-public").addEventListener("click",()=>submit(async()=>{state=await api("POST",path("/incident/source"),{source:"public_fixed",revision:state.revision});activeStep=5;}));
}
function syncTrap() {
  if(activeStep!==3 || !$("#trap-unknown")) return;
  const unknown=!!values()["trap-unknown"];
  for(const key of ["trap-attempt","trap-result","trap-reason"]) {const node=$(`#${key}`);if(node){node.required=!unknown;node.disabled=unknown || submitting || state.stage==="approved";}}
}
function renderSkippedStep() {
  $("#content").innerHTML='<div class="empty-state"><h3>준비된 공개 사례를 사용하고 있습니다</h3><p>직접 경험한 대응과 성공 기준은 입력하지 않아도 됩니다.<br>다음을 눌러 사례 내용과 출처를 확인하세요.</p></div>';
}
function renderTrap() {
  if(state.incident_source==="public_fixed") return renderSkippedStep();
  form(`${input("trap-attempt","처음 시도한 조치",{required:true,placeholder:"문제를 해결하려고 가장 먼저 무엇을 바꿨나요?"})}${input("trap-result","시도한 뒤의 결과",{required:true,placeholder:"나아진 부분과 계속 남은 증상"})}${input("trap-reason","해결되지 않았다고 판단한 이유",{required:true,placeholder:"처음 판단과 실제 원인을 구분한 근거"})}${checkbox("trap-unknown","실패한 시도가 없거나 확인하지 못했습니다.")}<p class="source-note">확인된 실패 경험을 바탕으로 과제의 함정 질문을 만듭니다.</p>`,async()=>{
    if(!changed(3) && state.trap_answers) return;
    if(!["trap_interview","success_interview","incident_review"].includes(state.stage)) await revise("trap");
    state=await api("POST",path("/trap"),{revision:state.revision,attempted_fix:values()["trap-attempt"],observed_result:values()["trap-result"],why_failed:values()["trap-reason"],unknown:values()["trap-unknown"]});
  });
}
function renderSuccess() {
  if(state.incident_source==="public_fixed") return renderSkippedStep();
  const pending=state.answer_questions || [];
  form(`${pending.length ? `<section class="answer-followups"><h3>답안을 정리하기 전에 확인할 내용</h3>${pending.map(q=>input(`clarification:${q.question_id}`,q.question,{required:true})).join("")}</section>` : ""}${successFields.map(([key,label,hint])=>input(`success:${key}`,label,{required:key!=="alternatives",hint})).join("")}${state.answer_clarifications?.length ? `<details><summary>이전에 확인한 추가 답변</summary>${state.answer_clarifications.filter(q=>!pending.some(p=>p.question_id===q.question_id)).map(q=>input(`clarification:${q.question_id}`,q.question)).join("")}</details>` : ""}`,async()=>{
    if(!changed(4) && state.answer_validation?.passed && !pending.length) return;
    if(!["success_interview","incident_review"].includes(state.stage)) await revise("success");
    const answers=Object.fromEntries(successFields.map(([key])=>[key,values()[`success:${key}`]]));
    const clarification_answers=Object.fromEntries(Object.entries(values()).filter(([key])=>key.startsWith("clarification:")).map(([key,value])=>[key.slice(14),value]));
    state=await api("POST",path("/success"),{...answers,clarification_answers,revision:state.revision});
  });
}
function reviewedIncident() {
  const incident=clone(state.incident_draft);
  if(state.incident_source==="public_fixed") return incident;
  for(const key of Object.keys(incidentFields)) incident[key]=key==="accepted_fixes" ? values(5)[`incident:${key}`].split("\n").map(s=>s.trim()).filter(Boolean) : values(5)[`incident:${key}`].trim();
  incident.known_incident_cases=(incident.known_incident_cases || []).map(c=>({...c,interview_text:values(5)[`case-text:${c.case_id}`].trim(),answer_text:values(5)[`case-answer:${c.case_id}`].trim()}));
  return incident;
}

async function readChatEvents(response, onEvent) {
  if (!response.body) throw Error("응답 연결을 열지 못했습니다.");
  const reader = response.body.getReader(), decoder = new TextDecoder();
  let buffer = "";
  try {
    while (true) {
      const {value, done} = await reader.read();
      buffer = (buffer + decoder.decode(value, {stream:!done})).replace(/\r\n/g, "\n");
      let boundary;
      while ((boundary = buffer.indexOf("\n\n")) >= 0) {
        const frame = buffer.slice(0, boundary); buffer = buffer.slice(boundary + 2);
        const lines = frame.split("\n"), event = lines.find(line => line.startsWith("event:"))?.slice(6).trim();
        const data = lines.filter(line => line.startsWith("data:")).map(line => line.slice(5).trimStart()).join("\n");
        if (data) onEvent(event || "message", JSON.parse(data));
      }
      if (done) break;
    }
  } finally { await reader.cancel(); reader.releaseLock(); }
}

function answerValidationHtml() {
  const record=state.answer_validation;
  if(!record) return "";
  return `<details class="review-evidence"><summary>기준 답안 검토 근거</summary><section class="answer-validation"><p>인터뷰 원문과 답안을 대조한 결과입니다. 실제 시스템에서 테스트를 실행한 결과는 아닙니다.</p><div class="validation-checks">${record.checks.map(check=>`<details class="validation-check ${esc(check.status)}"><summary><strong>${checkLabels[check.topic]}</strong><span>${checkStatus[check.status]}</span></summary><p>${esc(check.reason)}</p></details>`).join("")}</div><details><summary>판단에 사용한 인터뷰 근거</summary>${record.claims.map(claim=>`<article class="claim-check"><strong>${claim.is_trap ? "실패한 대응" : "성공 기준"} · ${checkStatus[claim.status]}</strong><p>${esc(claim.text)}</p>${claim.evidence.map(quote=>`<blockquote>${esc(quote)}</blockquote>`).join("")}<small>${esc(claim.reason)}</small></article>`).join("")}</details><details><summary>해법과 첫 대응의 판별 이유</summary>${record.probes.map(probe=>`<article class="claim-check"><strong>${probe.probe_id==="p1" ? "확인된 조치" : "실패한 첫 대응"} · ${{accept:"인정",reject:"요구 미충족",needs_information:"판정 보류"}[probe.verdict]}</strong><p>${esc(probe.reason)}</p></article>`).join("")}</details></section></details>`;
}
function answerHtml(text) {
  return String(text || "").split(/\n(?=\[[^\]\n]+\])/).map(part=>{
    const match=part.match(/^\[([^\]\n]+)\]\s*([\s\S]*)$/);
    return match ? `<div class="review-answer-part"><h4>${esc(match[1])}</h4><p class="review-prose">${esc(match[2])}</p></div>` : `<p class="review-prose">${esc(part)}</p>`;
  }).join("");
}
function syncCaseReview() {
  if(activeStep!==5) return;
  const edited=caseEdited(), validate=$("#validate-incident"), notice=$("#validation-stale");
  if(notice) notice.hidden=!edited;
  const trace=$("#success-trace");
  if(edited && trace && window.InterviewSuccessTrace) trace.innerHTML=window.InterviewSuccessTrace.stale();
  if(validate) {
    validate.hidden=state.stage==="approved" || (!edited && !!state.answer_validation?.passed);
    validate.disabled=submitting || state.stage==="approved" || upstreamChange()>=0 || !!state.answer_questions?.length;
  }
}
function renderCaseReview() {
  const incident=state.incident_draft;
  if(!incident) return unavailable("사례 인터뷰와 성공 기준을 작성하면 확인할 사례와 기준 답안이 준비됩니다.");
  const isPublic=state.incident_source==="public_fixed";
  let content;
  if(isPublic) {
    let sourceUrl=null;
    try {const url=new URL(incident.url);if(["http:","https:"].includes(url.protocol)) sourceUrl=url.href;} catch { /* 유효한 원문 링크가 있을 때만 연결한다. */ }
    content=`<article class="public-incident"><h3>${esc(incident.title)}</h3><section class="incident-source"><h4>출처</h4><p><strong>${esc(incident.org)}</strong> ${sourceUrl ? `<a href="${esc(sourceUrl)}" target="_blank" rel="noopener noreferrer">원문 보기 (새 창)</a>` : '<span>원문 링크가 없습니다.</span>'}</p><p class="source-note">게시일 · ${esc(incident.published || "날짜 정보 없음")}</p></section>${[["관찰된 문제",incident.symptom],["확인된 원인",incident.root_cause],["해결의 핵심",incident.key_insight]].map(([label,text])=>`<section class="incident-section"><h4>${label}</h4><p>${esc(text)}</p></section>`).join("")}<section class="incident-section"><h4>인정할 수 있는 해결 방법</h4><ul>${(incident.accepted_fixes || []).map(fix=>`<li>${esc(fix)}</li>`).join("")}</ul></section></article>`;
  } else {
    const v=values(), entries=incident.known_incident_cases || [], main=entries.find(entry=>!entry.is_trap), trap=entries.find(entry=>entry.is_trap), unknown=!!state.trap_answers?.unknown;
    const concerns=[...new Set([...(state.answer_questions || []).map(q=>q.question),...(state.answer_validation?.issues || [])])];
    const fixes=(v["incident:accepted_fixes"] || "").split("\n").filter(line=>line.trim());
    content=`<article class="review-document"><header><h3>${esc(v["incident:title"])}</h3></header>${concerns.length ? `<section class="review-attention"><h4>추가로 확인할 내용</h4><ul>${concerns.map(text=>`<li>${esc(text)}</li>`).join("")}</ul></section>` : !state.answer_validation ? '<p class="source-note">기준 답안 검토가 필요합니다. 아래에서 검토한 뒤 다음으로 진행할 수 있습니다.</p>' : ""}<p id="validation-stale" role="status" hidden>내용을 수정했습니다. 수정한 답안을 검토한 뒤 다음으로 진행해 주세요.</p><section class="review-section"><h3>문제와 원인</h3><dl class="review-facts"><dt>관찰된 증상</dt><dd class="review-prose">${esc(v["incident:symptom"])}</dd><dt>확인한 원인</dt><dd class="review-prose">${esc(v["incident:root_cause"])}</dd></dl></section><section class="review-section"><h3>해결 방법과 성공 기준</h3><div class="review-action"><h4>적용한 조치</h4><ul>${fixes.map(fix=>`<li>${esc(fix)}</li>`).join("")}</ul></div>${main ? answerHtml(v[`case-answer:${main.case_id}`]) : answerHtml(v["incident:key_insight"])}</section><section class="review-section"><h3>${unknown ? "가상 대응을 판단하는 기준" : "첫 대응이 해결하지 못한 이유"}</h3>${unknown ? '<p class="source-note">실패한 첫 시도는 인터뷰에서 확인하지 못했습니다. 아래 내용은 사례를 바탕으로 정리한 가상 대응입니다.</p>' : ""}${trap ? answerHtml(v[`case-answer:${trap.case_id}`]) : `<dl class="review-facts"><dt>${unknown ? "가상 대응" : "처음 시도한 대응"}</dt><dd class="review-prose">${esc(v["incident:naive_fix"])}</dd><dt>${unknown ? "성립하지 않는 이유" : "해결되지 않은 이유"}</dt><dd class="review-prose">${esc(v["incident:why_naive_fails"])}</dd></dl>`}</section></article><details class="review-editor"><summary>사례·답안 수정</summary><div class="stack">${entries.map(entry=>`<section class="case-section"><h3>${entry.is_trap ? "처음 시도한 대응" : "확인된 사례"}</h3>${input(`case-text:${entry.case_id}`,"확인한 내용과 근거",{rows:5,required:true,maxlength:12000})}${input(`case-answer:${entry.case_id}`,entry.is_trap ? "실패를 가르는 기준 답안" : "성공 기준과 기준 답안",{rows:7,required:true,maxlength:12000})}</section>`).join("")}<details><summary>문제 요약과 원인 수정</summary><div class="stack">${Object.entries(incidentFields).map(([key,label])=>input(`incident:${key}`,label,{rows:3,required:key!=="notes",maxlength:12000})).join("")}</div></details></div></details><div class="validation-action"><button type="button" id="validate-incident" class="btn">수정한 답안 검토</button></div>${answerValidationHtml()}<details><summary>인터뷰 원문 보기</summary>${entries.map(entry=>`<section class="review-source"><h4>${entry.is_trap ? "처음 시도한 대응" : "확인된 사례"}</h4><p class="review-prose">${esc(v[`case-text:${entry.case_id}`])}</p></section>`).join("")}</details>`;
  }
  form(content,async()=>{
    if(state.incident_confirmation && !caseEdited()) return;
    const reviewed=reviewedIncident();
    if(state.stage!=="incident_review") await revise("incident");
    state=await api("POST",path("/incident/confirm"),{incident:reviewed,revision:state.revision});
  });
  $("#validate-incident")?.addEventListener("click",()=>submit(async()=>{
    const reviewed=reviewedIncident();
    if(state.stage!=="incident_review") await revise("incident");
    state=await api("POST",path("/incident/validate"),{incident:reviewed,revision:state.revision});
    group(5).applied=clone(values(5));draftVersion++;
    if(state.stage==="success_interview") activeStep=4;
  }));
}
function renderCompetencies() {
  if(!state.incident_confirmation) return unavailable("사례·답안 확인에서 다음을 눌러 이 사례로 진행해 주세요.");
  if(!competencyOptions) {
    $("#content").innerHTML='<p class="source-note" role="status">평가할 역량을 불러오고 있습니다…</p>';
    const id=state.interview_id;
    api("GET",path("/competencies")).then(data=>{if(state.interview_id!==id)return;competencyOptions=data;drafts["7"]=Flow.mergeDraft(group(6),defaults(6));draftVersion++;if(activeStep===6){render();flushDrafts().catch(showError);}}).catch(showError);
    return;
  }
  const selected=values().competencies || [];
  const templates=competencyOptions.coding_templates || [];
  form(`<p class="source-note">선택한 역량을 기준으로 과제를 생성합니다. 처음 생성할 때는 시간이 걸릴 수 있습니다.</p><label class="field">코딩 환경<select id="coding-template" data-draft="template_id" required><option value="">코딩 환경을 선택하세요</option>${templates.map(t=>`<option value="${esc(t.template_id)}" ${values().template_id===t.template_id ? "selected" : ""}>${esc(t.label)}</option>`).join("")}</select></label><div class="selection-heading"><h3>평가할 역량</h3><span id="competency-count">${selected.length} / 3 선택</span></div><div id="competency-list" class="choice-list">${competencyOptions.competencies.map(c=>`<label><input type="checkbox" name="competency" value="${esc(c.competency_id)}" ${selected.includes(c.competency_id) ? 'checked' : ''}><span><strong>${esc(c.label)}</strong>${c.description ? `<small>${esc(c.description)}</small>` : ''}</span></label>`).join("")}</div>`,async()=>{
    const ids=values().competencies;
    if(!changed(6) && state.spec?.common_task?.task_kind==="feature") return;
    if(state.stage!=="competencies") await revise("common");
    state=await api("POST",path("/competencies"),{competency_ids:ids,template_id:values().template_id,revision:state.revision});
    $("#step-hint").textContent="과제를 생성하고 있습니다…";
    state=await api("POST",path("/generate"),{competency_ids:ids,template_id:values().template_id,revision:state.revision});
  });
}
function taskPreview(task) {
  return `<section class="task-summary"><p class="section-label">${task.track==="common" ? "기본 과제" : "추가 과제"}</p><h3>${esc(task.title)}</h3><p>${esc(task.scenario)}</p>${task.deliverables?.length ? `<ul>${task.deliverables.map(text=>`<li>${esc(text)}</li>`).join("")}</ul>` : ""}${task.requirements?.length ? `<h4>구현할 기능</h4><ul>${task.requirements.map(r=>`<li>${esc(r.text)}</li>`).join("")}</ul><h4>공개 확인 조건</h4><ul>${(task.acceptance_public || []).map(a=>`<li>${esc(a.text)}</li>`).join("")}</ul><details><summary>내부 검증 조건과 인정할 해법</summary><ul>${(task.acceptance_hidden || []).map(a=>`<li>${esc(a.text)}</li>`).join("")}</ul><ul>${(task.accepted_designs || []).map(d=>`<li>${esc(d.summary)} · ${esc(d.conditions)}</li>`).join("")}</ul></details>` : ""}${task.artifacts?.length ? `<details class="task-materials"><summary>지원자 제공 자료 ${task.artifacts.length}개</summary>${task.artifacts.map(material=>`<article><h4>${esc(material.title)}</h4><pre class="review">${esc(material.content)}</pre></article>`).join("")}</details>` : ""}</section>`;
}
function answerHint(key,id,revision,question) {
  if(!answerHints.has(key)) {
    const materialId=/(^|[^A-Za-z0-9])[aA][0-9]+(?![A-Za-z0-9])/;
    let cached;
    try { cached=localStorage.getItem(key); } catch { /* 저장 공간 없이도 현재 탭에서 재사용한다. */ }
    const pending=cached && !materialId.test(cached) ? Promise.resolve(cached) :
      api("POST",path(`/answers/${encodeURIComponent(id)}/draft`),{revision,question})
        .then(({answer})=>{
          if(materialId.test(answer)) throw Error("기준 답안 초안에 내부 자료 ID가 포함되었습니다.");
          try { localStorage.setItem(key,answer); } catch { /* 현재 탭의 결과는 유지한다. */ }
          return answer;
        })
        .catch(error=>{answerHints.delete(key);throw error;});
    answerHints.set(key,pending);
  }
  return answerHints.get(key);
}
function bindAnswerHint(panel) {
  const id=panel.dataset.answerHint;
  const question=document.getElementById(`question-${id.replaceAll(":","-")}`);
  const answer=document.getElementById(`answer-${id.replaceAll(":","-")}`);
  const status=panel.querySelector('[role="status"]');
  const spec=state.spec;
  const condition=spec.targeted_questions.find(q=>q.question_id===id).hidden_condition;
  let pendingText;
  const canAccept=()=>!answer.disabled && !answer.value && !!answer.placeholder;
  const updateHint=()=>{
    if(answer.placeholder) status.textContent="";
  };
  function applyHint() {
    if(!canAccept()) return false;
    answer.value=answer.placeholder;
    answer.placeholder="";
    status.textContent="초안을 입력했습니다. 답안을 검토해 주세요.";
    answer.dispatchEvent(new Event("input",{bubbles:true}));
    answer.focus();
    return true;
  }
  answer.addEventListener("focus",showHint);
  answer.addEventListener("input",()=>{updateHint();showHint();});
  question.addEventListener("input",()=>{
    answer.placeholder="";
    status.textContent="";
    updateHint();
  });
  question.addEventListener("change",showHint);
  answer.addEventListener("keydown",event=>{
    if(event.key==="Tab" && !event.shiftKey && !event.altKey && !event.ctrlKey &&
      !event.metaKey && !event.isComposing && applyHint()) event.preventDefault();
  });
  async function showHint() {
    const revision=state.revision, text=question.value.trim();
    if(state.stage!=="task_review" || upstreamChange()>=0 || !text || answer.value ||
      answer.placeholder || pendingText===text) return;
    const current=()=>answer.isConnected && state.revision===revision && question.value.trim()===text;
    const key="interview-answer-hint:v1:"+JSON.stringify([state.interview_id,spec.common_task.task_id,id,condition,text]);
    pendingText=text;
    status.textContent="기준 답안 초안을 만들고 있습니다…";
    try {
      const draft=await answerHint(key,id,revision,text);
      if(!current()) return;
      answer.placeholder=draft;
      updateHint();
    } catch(error) {
      if(current()) status.textContent=`${error.message} 빈 답안 입력란을 다시 선택하면 재시도합니다.`;
    } finally {
      if(pendingText===text) pendingText=undefined;
    }
  }
  showHint();
}
function renderTaskReview() {
  const spec=state.spec;
  if(!spec) return unavailable("평가 역량을 선택하고 다음을 누르면 과제 초안이 생성됩니다.");
  if(spec.common_task.task_kind!=="feature") {
    unavailable("이전 진단 명세입니다. 평가 역량 단계에서 코딩 환경을 선택하고 과제를 다시 생성해 주세요.");
    const button=document.createElement("button");button.type="button";button.className="btn";button.textContent="코딩 과제 생성으로 이동";
    button.addEventListener("click",()=>visit(6));$("#content").append(button);return;
  }
  const targeted=spec.targeted_questions.map((q,i)=>`<div class="question-section">
    ${input(`question:${q.question_id}`,`심화 질문 ${i+1}`,{required:true,rows:3,maxlength:4000})}
    ${input(`answer:${q.question_id}`,"기준 답안",{required:true,rows:4,maxlength:4000})}
    ${state.stage==="task_review" ? `<div class="validation-action" data-answer-hint="${esc(q.question_id)}">
      <span role="status" class="source-note"></span>
    </div>` : ""}
  </div>`).join("");
  form(`${taskPreview(spec.common_task)}${spec.extension_slots.length ? `<details><summary>추가 과제 ${spec.extension_slots.length}개</summary>${spec.extension_slots.map(taskPreview).join("")}</details>` : ""}<section class="case-section"><h3>사례 심화 질문과 기준 답안</h3>${targeted}</section><details><summary>전체 과제 명세 JSON</summary><pre class="review">${esc(JSON.stringify(spec,null,2))}</pre></details>`,async()=>{
    if(!changed(7) && Flow.taskReviewed(state)) return;
    const v=values(), original=state.spec;
    if(changed(7,key=>key.startsWith("question:"))) {
      state=await api("POST",path("/revise"),{target:"questions",note:"질문 문안 수정",targeted_questions:original.targeted_questions.map(q=>({...q,question:v[`question:${q.question_id}`]})),revision:state.revision});
    }
    state=await api("POST",path("/answers"),{answers:Object.fromEntries(original.targeted_questions.map(q=>[q.question_id,v[`answer:${q.question_id}`]])),revision:state.revision});
  });
  document.querySelectorAll("[data-answer-hint]").forEach(bindAnswerHint);
}
function renderApproval() {
  if(!state.spec) return unavailable("과제 검토를 마치면 승인할 내용을 확인할 수 있습니다.");
  const approved=state.stage==="approved";
  const codingReady=state.spec.common_task.task_kind==="feature" && state.spec.common_task.template_id;
  form(`${approved ? '<div class="approval-complete"><h3>명세 승인 완료</h3><p>코딩 과제를 생성한 뒤 빌드 화면에서 시작 코드와 테스트를 검토하세요.</p></div>' : ''}<dl class="approval-summary"><dt>채용 공고</dt><dd>${esc(state.title?.startsWith(state.company) ? state.title : `${state.company} · ${state.title}`)}</dd><dt>사례</dt><dd>${esc(state.incident_confirmed?.title || state.incident_draft?.title)}</dd><dt>평가 역량</dt><dd>${(state.competency_ids || []).map(id=>esc(competencyOptions?.competencies.find(c=>c.competency_id===id)?.label || state.spec.common_task.target_competencies.find(c=>c.competency_id===id)?.label || "선택한 역량")).join(" · ")}</dd><dt>과제</dt><dd>${esc(state.spec.common_task.title)}</dd></dl>${approved ? `<p class="source-note">승인된 판본은 수정할 수 없습니다. 상단 단계를 눌러 검토 내용을 확인할 수 있습니다.</p>` : `<section class="review-signoff">${checkbox("approval-ack","사례·과제·기준 답안을 검토했고, 이 판본으로 평가를 진행합니다.")}${input("approver","승인자 이름",{required:true,type:"text",maxlength:200})}<p class="source-note">승인하면 현재 판본이 고정됩니다.</p></section>`}`,async()=>{
    const result=await api("POST",path("/approve"),{reviewer:values().approver,revision:state.revision});
    state=await api("GET",path());state.approved_revision=result.revision;
  });
  if(approved && codingReady) {
    const button=document.createElement("button");button.type="button";button.className="btn primary";button.textContent="코딩 과제 생성";button.setAttribute("data-build","");
    button.addEventListener("click",async()=>{
      button.disabled=true;
      try {
        const result=await api("POST",path("/builds"),{revision:state.revision});
        location.href=result.url;
      } catch(error) {showError(error);button.disabled=false;}
    });
    $("#content").append(button);
  }
}

const postingQuery = $("#posting-query");
const postingResults = $("#posting-results");
const postingSearchStatus = $("#posting-search-status");
let searchTimer, searchVersion = 0, searchComposing = false;
let postingHits = [], postingHasMore = false, postingListedQuery = "";
function renderPostingResults(query) {
  postingListedQuery = query;
  postingSearchStatus.textContent = postingHits.length
    ? query ? `검색 결과 ${postingHits.length}건` : `전체 공고 · ${postingHits.length}건 표시`
    : query ? "검색 결과가 없습니다." : "등록된 공고가 없습니다.";
  postingResults.innerHTML = postingHits.length ? `<ul class="posting-list">${postingHits.map(hit => `<li><button class="posting-hit" type="button" data-posting="${esc(hit.posting_id)}"><span class="posting-info"><strong>${esc(hit.title || hit.position_name || "채용 공고")}</strong><small>${esc(hit.company || "회사 정보 없음")}</small></span><span class="posting-action">사례 인터뷰 시작 <span aria-hidden="true">→</span></span></button></li>`).join("")}</ul>${postingHasMore ? '<button class="link-btn" type="button" data-more-postings>공고 더 보기</button>' : ""}`
    : `<p class="posting-empty">${query ? "다른 회사명이나 직무명을 입력해 보세요.<br>" : ""}등록된 공고가 없다면 ‘새 공고 인터뷰’로 시작할 수 있습니다.</p>`;
}
function queuePostingSearch(immediate = false, append = false) {
  clearTimeout(searchTimer);
  const version = ++searchVersion;
  const query = postingQuery.value.trim();
  if (query !== postingListedQuery) append = false;
  if (searchComposing) return;
  const search = async () => {
    if (version !== searchVersion || searchComposing) return;
    if (!append) {postingHits = []; postingHasMore = false; postingResults.innerHTML = "";}
    const more = postingResults.querySelector('[data-more-postings]');
    if (more) more.disabled = true;
    postingResults.setAttribute("aria-busy", "true");
    postingSearchStatus.textContent = query ? "공고를 검색하고 있습니다…" : "공고를 불러오고 있습니다…";
    try {
      const hits = await api("GET", `/postings?pilot_only=false&limit=20&offset=${append ? postingHits.length : 0}&q=${encodeURIComponent(query)}`);
      if (version !== searchVersion) return;
      postingHits = append ? [...postingHits, ...hits] : hits;
      postingHasMore = hits.length === 20;
      renderPostingResults(query);
    } catch (error) {
      if (version !== searchVersion) return;
      if (append) renderPostingResults(query);
      else postingResults.innerHTML = '<button class="btn" type="button" data-retry-search>다시 불러오기</button>';
      postingSearchStatus.textContent = `공고를 불러오지 못했습니다. ${error.message}`;
    } finally {
      if (version === searchVersion) postingResults.setAttribute("aria-busy", "false");
    }
  };
  if (immediate) search();
  else searchTimer = setTimeout(search, 300);
}
postingQuery.addEventListener("input", event => { if (!event.isComposing && !searchComposing) queuePostingSearch(); });
postingQuery.addEventListener("compositionstart", () => { searchComposing = true; queuePostingSearch(); });
postingQuery.addEventListener("compositionend", () => { searchComposing = false; queuePostingSearch(); });
$("#posting-search-form").addEventListener("submit", event => { event.preventDefault(); if (!searchComposing && !submitting) queuePostingSearch(); });
postingResults.addEventListener("click", async event => {
  if (event.target.closest("[data-more-postings]")) { queuePostingSearch(true, true); return; }
  if (event.target.closest("[data-retry-search]")) { queuePostingSearch(true); return; }
  const button = event.target.closest("[data-posting]");
  if (!button || submitting) return;
  clearTimeout(searchTimer);
  ++searchVersion;
  const controls = [postingQuery, $("#use-existing"), $("#use-new"), ...postingResults.querySelectorAll("button")];
  controls.forEach(control => control.disabled = true);
  button.setAttribute("aria-busy", "true");
  const action = button.querySelector(".posting-action");
  action.textContent = "인터뷰 여는 중…";
  try {
    await submit(async () => {
      state = await api("POST", "/interviews/from-posting", {posting_id:button.dataset.posting});
      history.replaceState(null, "", `?interview=${encodeURIComponent(state.interview_id)}`);
    });
    if (state) $("#current-title").focus();
    else postingSearchStatus.textContent = `인터뷰를 열지 못했어요. ${$("#status").textContent} 공고를 다시 눌러 주세요.`;
  } finally {
    controls.forEach(control => control.disabled = false);
    button.removeAttribute("aria-busy");
    action.innerHTML = '사례 인터뷰 시작 <span aria-hidden="true">→</span>';
  }
});
$("#use-existing").addEventListener("click",()=>{ $("#existing-posting-panel").hidden=false;$("#new-posting-panel").hidden=true;$("#use-existing").setAttribute("aria-pressed","true");$("#use-new").setAttribute("aria-pressed","false"); });
$("#use-new").addEventListener("click",()=>{ $("#existing-posting-panel").hidden=true;$("#new-posting-panel").hidden=false;$("#use-existing").setAttribute("aria-pressed","false");$("#use-new").setAttribute("aria-pressed","true"); });

$("#start-form").addEventListener("submit",event=>{event.preventDefault();submit(async()=>{
  state=await api("POST","/interviews",{company:$("#company").value,title:$("#title").value});
  history.replaceState(null,"",`?interview=${encodeURIComponent(state.interview_id)}`);
});});
$("#interview-progress").addEventListener("click",event=>{
  const button=event.target.closest("[data-step]");
  if(button) return visit(Number(button.dataset.step));
});
$("#step-previous").addEventListener("click",()=>visit(Flow.previousIndex(state,activeStep)));
$("#step-next").addEventListener("click",()=>{
  const current=$("#step-form");
  if(current) current.requestSubmit(); else runNext();
});
function onEdit(event) {
  if(!state || state.stage==="approved") return;
  capture();
  syncCaseReview();
  syncTrap();updateFooter();updateSaveStatus();
  if(activeStep===6 && $("#competency-count")) $("#competency-count").textContent=`${values().competencies.length} / 3 선택`;
  clearTimeout(draftTimer);
  if(!composing && !event.isComposing && !submitting) draftTimer=setTimeout(()=>flushDrafts().catch(showError),650);
}
$("#content").addEventListener("input",onEdit);
$("#content").addEventListener("change",onEdit);
$("#content").addEventListener("compositionstart",()=>{composing=true;clearTimeout(draftTimer);});
$("#content").addEventListener("compositionend",event=>{composing=false;onEdit(event);});
$("#retry-save").addEventListener("click",()=>flushDrafts().catch(showError));
window.addEventListener("resize",centerCurrentStep);
window.addEventListener("beforeunload",event=>{if(state?.stage!=="approved" && draftVersion>savedVersion){event.preventDefault();event.returnValue="";}});
renderChrome();
const existing=new URLSearchParams(location.search).get("interview");
if(existing) submit(async()=>{state=await api("GET",`/interviews/${encodeURIComponent(existing)}`);});
else queuePostingSearch(true);
