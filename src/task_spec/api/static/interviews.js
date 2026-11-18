"use strict";
const $ = (s) => document.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"})[c]);
let state = null;
let preview = null;
let submitting = false;
const briefQuestions = [
  {label: "채용 목적", replies: [
    "늘어나는 업무를 안정적으로 처리할 담당자가 필요합니다.",
    "반복해서 발생하는 운영 문제의 원인을 찾고 개선할 담당자가 필요합니다.",
    "새로운 기능이나 서비스를 기획 단계부터 출시까지 맡을 담당자가 필요합니다.",
  ]},
  {label: "담당 업무와 책임", replies: [
    "핵심 업무를 계획하고 실행한 뒤 결과를 검증하는 일을 맡습니다.",
    "운영 중 발생하는 문제를 파악하고, 우선순위를 정해 대응과 재발 방지를 맡습니다.",
    "유관 부서의 요구사항을 정리하고 합의한 일정에 맞춰 결과물을 전달합니다.",
  ]},
  {label: "필수·우대 조건", replies: [
    "필수는 유사 업무를 독립적으로 수행한 경험입니다. 업무 절차를 개선한 경험을 우대합니다.",
    "필수는 자료를 바탕으로 문제를 진단하고 판단 근거를 설명하는 능력입니다. 운영 개선 경험을 우대합니다.",
    "필수는 이해관계자와 범위·일정을 조율한 경험입니다. 신규 프로젝트를 시작한 경험을 우대합니다.",
  ]},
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
const openingIncidentQuestion = "어떤 증상이 관찰됐고, 어떤 조건에서 나타났나요?";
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
async function api(method, path, body) {
  const response = await fetch(path, {method, headers: body ? {"Content-Type":"application/json"} : {}, body: body ? JSON.stringify(body) : undefined});
  const data = await response.json();
  if (!response.ok) throw Error(data.error?.message || `HTTP ${response.status}`);
  return data;
}
const path = (suffix = "") => `/interviews/${encodeURIComponent(state.interview_id)}${suffix}`;
const submit = async (fn) => { if (submitting) return; submitting = true; try { $("#status").textContent = "처리 중…"; await fn(); $("#status").textContent = ""; render(); } catch (error) { $("#status").textContent = error.message; } finally { submitting = false; } };
function form(html, handler) {
  $("#content").innerHTML = html;
  $("#content form")?.addEventListener("submit", (event) => { event.preventDefault(); submit(handler); });
}
function incidentConversation() {
  const messages = state.incident_messages || [];
  const conversation = messages[0]?.role === "assistant" ? messages
    : [{role: "assistant", text: openingIncidentQuestion}, ...messages];
  if (state.stage === "incident_interview" && conversation.at(-1).role === "user") {
    return [...conversation, {role: "assistant", text: "사례에 추가할 정보나 정정할 내용이 있나요?"}];
  }
  return conversation;
}

function activeBriefQuestions() {
  const registered = state.registered_posting;
  return registered ? briefQuestions.filter(({field}) => registered.question_fields.includes(field)) : briefQuestions;
}

function renderChat(stage) {
  const isBrief = stage === "brief";
  const messages = isBrief ? state.messages : incidentConversation();
  const missing = state.incident_missing || [];
  let incidentTopic = missing.length === 1 ? missing[0] : "general";
  if (!state.incident_messages?.length) incidentTopic = "symptom";
  const replies = isBrief ? activeBriefQuestions()[state.brief.length].replies
    : incidentReplies[incidentTopic] || incidentReplies.general;
  const bubbles = messages.map((message, index) =>
    `<div class="bubble ${esc(message.role)}"${index === messages.length - 1 && message.role === "assistant" ? ' id="current-question" tabindex="-1"' : ""}>${esc(message.text)}</div>`
  ).join("");
  form(`<div class="stack">
    ${isBrief ? "" : "<h3>실제 사례 인터뷰</h3>"}
    <div class="chat">${bubbles}</div>
    <form class="stack" id="reply-form">
      <fieldset class="stack chat-controls">
        <legend>추천 답변</legend>
        ${isBrief ? "" : '<p class="reply-hint">예시의 […]에 확인한 내용을 넣어 주세요.</p>'}
        <div class="reply-options">${replies.map((reply, index) =>
          `<button class="btn" type="button" data-reply-option="${index}">${esc(reply)}</button>`
        ).join("")}</div>
        <div class="actions">
          <button class="btn small" type="button" id="reply-direct">직접 입력</button>
          <button class="btn small" type="button" id="reply-undecided">아직 미정</button>
        </div>
        <label class="field">답변<textarea id="reply" required maxlength="4000"${messages.at(-1)?.role === "assistant" ? ' aria-describedby="current-question"' : ""}></textarea></label>
        <button class="btn primary" type="submit">보내기</button>
      </fieldset>
    </form>
  </div>`, async () => {
    controls.disabled = true;
    try {
      state = await api("POST", path("/messages"), {text: reply.value, revision: state.revision});
    } finally {
      controls.disabled = false;
    }
    requestAnimationFrame(() => $("#current-question")?.focus({preventScroll: true}));
  });
  const controls = $("#reply-form fieldset");
  const reply = $("#reply");
  const validate = () => reply.setCustomValidity(reply.value.includes("[…]") ? "[…]에 실제 내용을 채워 주세요." : "");
  const fillReply = (text) => {
    reply.value = text;
    validate();
    reply.focus();
    const placeholder = text.indexOf("[…]");
    if (placeholder !== -1) reply.setSelectionRange(placeholder, placeholder + "[…]".length);
  };
  reply.addEventListener("input", validate);
  controls.querySelectorAll("[data-reply-option]").forEach((button) => {
    button.addEventListener("click", () => fillReply(replies[Number(button.dataset.replyOption)]));
  });
  $("#reply-direct").addEventListener("click", () => reply.focus());
  $("#reply-undecided").addEventListener("click", () => fillReply("미정"));
  const chat = $("#content .chat");
  chat.scrollTop = chat.scrollHeight;
}

function renderChecklist(stage) {
  const chatting = stage === "brief" || stage === "incident_interview";
  const brief = state.brief || [];
  const checklist = $("#answer-checklist");
  const cases = [];
  if (stage === "incident_interview" || state.incident_messages?.length) {
    for (const message of incidentConversation()) {
      if (message.role === "assistant") {
        cases.push({label: message.text});
      } else {
        if (!cases.length || cases.at(-1).answer !== undefined) {
          cases.push({label: "사례 추가·정정"});
        }
        cases.at(-1).answer = message.text;
      }
    }
    const latestCase = cases.at(-1);
    if (stage === "incident_interview" && latestCase && latestCase.answer === undefined) {
      latestCase.current = true;
    }
  }
  const group = (title, items) => `<h3>${title}</h3><ul>${items.map(({label, answer, current, fromPosting}) => {
    const undecided = answer === "미정" || answer === "아직 미정";
    let status = current ? "답변 중" : "대기";
    if (answer) status = undecided ? "아직 미정" : "저장됨";
    if (fromPosting) status = "공고에서 가져옴";
    return `<li${current ? ' aria-current="step"' : ""}><strong>${esc(label)}</strong>
      <small${answer && !undecided ? ' data-status="saved"' : ""}>${status}</small>
      ${answer && !undecided ? `<p>${esc(answer)}</p>` : ""}</li>`;
  }).join("")}</ul>`;
  const questions = activeBriefQuestions();
  const briefItems = questions.map(({label}, index) => ({
    label, answer: brief[index], current: stage === "brief" && index === brief.length,
  }));
  if (state.registered_posting) {
    for (const question of briefQuestions) {
      if (question.field && !questions.includes(question)) {
        briefItems.push({label: question.label, answer: state.team_context?.[question.field], fromPosting: true});
      }
    }
  }
  checklist.hidden = !chatting && !brief.length && !cases.length && !state.registered_posting;
  if (checklist.dataset.stage !== stage) {
    checklist.open = chatting;
    checklist.dataset.stage = stage;
  }
  $("#session-body").classList.toggle("with-checklist", chatting);
  $("#checklist-items").innerHTML = (cases.length ? group("실제 사례", cases) : "")
    + group(state.registered_posting ? "과제 범위" : "채용 방향", briefItems);
}

function render() {
  $("#start-panel").hidden = !!state;
  $("#session-panel").hidden = !state;
  if (!state) return;
  $("#session-id").textContent = `${state.interview_id} · 판본 ${state.revision}`;
  const stage = state.stage;
  const registered = state.registered_posting;
  $("#selected-posting").hidden = !registered;
  if (registered) {
    $("#posting-summary").textContent = state.company && !state.title.includes(state.company)
      ? `${state.company} · ${state.title}` : state.title;
    $("#posting-description").textContent = state.jd_text || "등록된 공고의 직무와 평가 역량을 사용합니다.";
  }
  renderChecklist(stage);
  $("#revision-actions").innerHTML = stage === "brief" ? "" : `${registered ? "" : '<button class="btn small" id="revise-jd">공고 수정</button>'}<button class="btn small" id="revise-project">프로젝트 수정</button>${state.incident_draft ? `<button class="btn small" id="revise-incident">사례 수정</button>` : ""}${state.spec ? `<button class="btn small" id="revise-common">공통 과제 재생성</button><button class="btn small" id="revise-questions">질문 목록 수정</button><button class="btn small" id="revise-rubrics">결과 기준 수정</button>` : ""}${registered ? "" : '<button class="btn small" id="revise-all">전체 다시 작성</button>'}`;
  for (const target of ["jd","project","incident","common","questions","rubrics","all"]) {
    $(`#revise-${target}`)?.addEventListener("click", () => submit(async () => {
      const note = prompt("수정 목적을 입력하세요.");
      if (!note) return;
      let text = null;
      if (target === "jd") text = prompt("공고 문안을 수정하세요.", state.jd_text || "");
      if (target === "project") text = prompt("프로젝트와 실제 사례 설명을 수정하세요.", projectText());
      if ((target === "jd" || target === "project") && text === null) return;
      let edits = {};
      if (target === "questions") {
        const raw = prompt("일반·짚은 질문 JSON을 수정하세요. 답은 다시 확인합니다.", JSON.stringify({general_questions:state.spec.general_questions,targeted_questions:state.spec.targeted_questions}, null, 2));
        if (raw === null) return;
        edits = JSON.parse(raw);
      }
      state = await api("POST", path("/revise"), {target, note, text, ...edits, revision: state.revision});
    }));
  }
  if (stage === "brief" || stage === "incident_interview") {
    renderChat(stage);
    if (stage === "incident_interview") sourceChoices();
  } else if (stage === "incident_review") {
    renderIncidentReview();
  } else if (stage === "jd_review") {
    form(`<h3>공고 문안 확인</h3><p>확정 전에 문장을 직접 고칠 수 있습니다.</p>${(state.jd_warnings || []).map((w) => `<p class="msg">${esc(w)}</p>`).join("")}<form class="stack"><textarea id="jd" rows="18" required>${esc(state.jd_text || "")}</textarea><button class="btn primary">문안 확인하고 직군 추천</button></form>`, async () => {state = await api("POST", path("/jd"), {text:$("#jd").value, revision:state.revision});});
  } else if (stage === "posting_review") {
    const sug = state.suggestion;
    const options = (xs) => xs.map((x) => `<option value="${esc(x.id)}">${esc(x.label || x.id)}</option>`).join("");
    form(`<h3>직군·업종 확인</h3><form class="stack"><label class="field">직군<select id="sub">${options(sug.sub_candidates)}</select></label><label class="field">업종<select id="industry">${options(sug.industry_candidates)}</select></label><label class="field">확인자<input id="reviewer" type="text" required maxlength="200"></label><button class="btn primary">공고 등록</button></form>`, async () => {state = await api("POST", path("/posting"), {suggestion_id:sug.suggestion_id, sub:$("#sub").value, industry_id:$("#industry").value, confirmed_by:$("#reviewer").value, revision:state.revision});});
    if (!sug.sub_candidates.length || !sug.industry_candidates.length) api("GET", path("/posting-options")).then((all) => {if (!sug.sub_candidates.length) $("#sub").innerHTML = options(all.subs);if (!sug.industry_candidates.length) $("#industry").innerHTML = options(all.industries);}).catch((e) => $("#status").textContent = e.message);
  } else if (stage === "project") {
    const projectInput = `<textarea id="project" rows="${registered ? 4 : 10}" aria-label="사례 설명">${esc(projectText())}</textarea>`;
    form(registered ? `<div class="stack"><h3>과제에 사용할 사례</h3><form class="stack">
      <details><summary>실제 사례에 대한 추가 정보</summary>${projectInput}</details>
      <button class="btn primary">실제 사례로 계속</button></form></div>`
      : `<h3>프로젝트 설명</h3><p>자유롭게 적거나 네 태그를 사용할 수 있습니다. 부족한 정보는 이어서 질문합니다. 실제 사례가 없으면 공개 사례를 직접 선택할 수 있습니다.</p><form class="stack"><textarea id="project" rows="10" placeholder="[개요]&#10;…&#10;[기능 명세]&#10;…&#10;[데이터 모델]&#10;…&#10;[알려진 문제]&#10;…">${esc(projectText())}</textarea><button class="btn primary">사례 인터뷰로 이동</button></form>`, async () => {state = await api("POST", path("/project"), {text:$("#project").value, revision:state.revision});});
    sourceChoices();
  } else if (stage === "competencies") {
    form(`<h3>평가할 역량 선택</h3><p>확인한 사례: ${esc(state.incident_confirmed?.title || "")}</p><p>온톨로지 수행준거가 있는 역량 2~3개를 선택합니다.</p><div id="choices">불러오는 중…</div>`, async () => {});
    api("GET", path("/competencies")).then((data) => {preview = data; $("#choices").innerHTML = `<form class="stack"><div class="choice-list">${data.competencies.map((c) => `<label><input type="checkbox" name="competency" value="${esc(c.competency_id)}" ${data.suggested_ids.includes(c.competency_id) ? "checked" : ""}>${esc(c.label)} <small>${esc(c.competency_id)}</small></label>`).join("")}</div><button class="btn primary">역량 확인하고 과제 생성</button></form>`; $("#choices form").addEventListener("submit", (event) => {event.preventDefault();submit(async () => {const ids = [...document.querySelectorAll('input[name="competency"]:checked')].map((x) => x.value);state = await api("POST", path("/competencies"), {competency_ids:ids, revision:state.revision});state = await api("POST", path("/generate"), {competency_ids:ids, revision:state.revision});});});}).catch((e) => $("#status").textContent = e.message);
  } else if (stage === "task_review") {
    const spec = state.spec;
    const q = spec.targeted_questions.map((x) => `<label class="field">${esc(x.question)}<small>숨은 조건: ${esc(x.hidden_condition)}</small><textarea data-answer="${esc(x.question_id)}" required>${esc(x.answer || "")}</textarea></label>`).join("");
    const team = spec.team_context;
    const teamReview = team ? `<details open><summary>인터뷰에서 확인한 팀 맥락</summary>
      <dl><dt>90일 내 기대 성과</dt><dd class="review">${esc(team.expected_outcome_90_days || "미정")}</dd>
      <dt>판단이 갈렸던 상황과 기준</dt><dd class="review">${esc(team.decision_situation || "미정")}</dd></dl>
      <p>팀의 제약이 과제 상황에 드러나고, 판단 기준이 제출물과 채점에 반영됐는지 확인하세요.</p></details>` : "";
    form(`<h3>과제 명세와 질문 확인</h3><p>사례: ${esc(spec.incident_source)} · 역량 ${esc(spec.competency_ids.join(", "))}</p>${teamReview}<div class="review"><strong>${esc(spec.common_task.title)}</strong>\n${esc(spec.common_task.scenario)}</div><details><summary>평가팀에 전달할 전체 명세 보기</summary><pre class="review">${esc(JSON.stringify(spec, null, 2))}</pre></details><h3>짚은 질문 답 확인</h3><form class="stack">${q}<button class="btn small">답 저장</button></form><h3>결과 평가 기준 확인</h3><p>성공 조건과 검증 근거를 사람이 읽는 항목으로 확인하세요. 과제별 배점 합계는 100점이어야 합니다. ${state.result_rubrics_confirmed ? "확인 완료" : "확인 필요"}</p><form id="rubric-form" class="stack">${rubricEditor(spec.result_rubrics)}<button class="btn small">결과 기준 확인·저장</button></form><form id="approve-form" class="stack"><label class="field">승인자<input id="approver" type="text" required maxlength="200"></label><button class="btn primary">명세 승인</button></form>`, async () => {const answers = Object.fromEntries([...document.querySelectorAll("[data-answer]")].map((x) => [x.dataset.answer,x.value]));state = await api("POST", path("/answers"), {answers, revision:state.revision});});
    updateRubricTotals();
    $("#rubric-editor").addEventListener("input", updateRubricTotals);
    $("#rubric-form").addEventListener("submit", (event) => {event.preventDefault();submit(async () => {state = await api("POST", path("/rubrics"), {result_rubrics:readRubricEditor(), revision:state.revision});});});
    $("#approve-form").addEventListener("submit", (event) => {event.preventDefault();submit(async () => {const result = await api("POST", path("/approve"), {reviewer:$("#approver").value, revision:state.revision});state = await api("GET", path());state.approved_revision = result.revision;});});
  } else if (stage === "approved") {
    $("#content").innerHTML = `<h3>승인 완료</h3><p>평가팀은 서비스 토큰으로 승인 목록과 판본 고정 명세를 받을 수 있습니다.</p><code>/evaluation/specs/${encodeURIComponent(state.interview_id)}/revisions/${state.approved_revision || state.revision - 1}</code>`;
  }
}
function sourceChoices() {
  const box = document.createElement("div");
  box.className = "actions";
  box.innerHTML = `<button class="btn small" id="choose-public">실제 사례를 확보하지 못함 · 공개 사례 검토</button>`;
  $("#content").append(box);
  $("#choose-public").addEventListener("click", () => submit(async () => {
    state = await api("POST", path("/incident/source"), {source:"public_fixed", revision:state.revision});
  }));
}
const incidentFields = {title:"사례 제목",symptom:"관찰된 증상과 발생 조건",root_cause:"확인된 원인",naive_fix:"흔한 대응",why_naive_fails:"흔한 대응이 실패하는 이유",key_insight:"원인을 가르는 단서",deep_structure:"일반화한 원리",accepted_fixes:"조치와 결과 · 항목마다 한 줄",notes:"맥락과 알려진 한계"};
function reviewedIncident() {
  const incident = {...state.incident_draft};
  if (state.incident_source === "public_fixed") return incident;
  for (const field of Object.keys(incidentFields)) {
    const input = document.querySelector(`[data-incident-field="${field}"]`);
    if (input) incident[field] = field === "accepted_fixes" ? input.value.split("\n").map((s) => s.trim()).filter(Boolean) : input.value.trim();
  }
  return incident;
}
function renderIncidentReview() {
  const incident = state.incident_draft;
  const isPublic = state.incident_source === "public_fixed";
  const fields = Object.entries(incidentFields).map(([key,label]) => `<label class="field">${esc(label)}<textarea data-incident-field="${key}" rows="3" ${isPublic ? "readonly" : ""} ${key === "notes" ? "" : "required"}>${esc(Array.isArray(incident[key]) ? incident[key].join("\n") : incident[key])}</textarea></label>`).join("");
  form(`<h3>사례 JSON 확인</h3><p>${isPublic ? "공개 사례를 선택했습니다. 내용을 검토하고 확인해야 과제 생성에 사용됩니다." : "인터뷰 답변으로 새로 정리한 사례입니다. 사실·원인·조치와 일반화한 원리를 검토해 주세요. 원문 검증 여부는 담당자 확인과 별도로 유지됩니다."}</p><form class="stack">${fields}<details><summary>전체 JSON과 인터뷰 근거</summary><pre class="review">${esc(JSON.stringify(incident, null, 2))}</pre><pre class="review">${esc(JSON.stringify(state.incident_evidence || {}, null, 2))}</pre></details><button type="button" class="btn small" id="download-incident">사례 JSON 다운로드</button><label class="field">사례 확인자<input id="incident-reviewer" required maxlength="200"></label><button class="btn primary">사례 확인하고 역량 선택</button></form>${isPublic ? `<button class="btn small" id="write-own-incident">인터뷰 사례 작성으로 돌아가기</button>` : `<form id="incident-answer-form" class="stack"><label class="field">정보 추가·정정<textarea id="incident-answer" required maxlength="4000"></textarea></label><button class="btn small">답변 반영해 사례 다시 작성</button></form>`}`, async () => {
    state = await api("POST", path("/incident/confirm"), {incident:reviewedIncident(),reviewer:$("#incident-reviewer").value,revision:state.revision});
  });
  $("#download-incident").addEventListener("click", () => {
    const url = URL.createObjectURL(new Blob([JSON.stringify(reviewedIncident(), null, 2)], {type:"application/json"}));
    const a = document.createElement("a"); a.href = url; a.download = `${incident.incident_id.replaceAll(":", "-")}.json`; a.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  });
  $("#write-own-incident")?.addEventListener("click", () => submit(async () => {
    state = await api("POST", path("/incident/source"), {source:"known_problem",revision:state.revision});
  }));
  $("#incident-answer-form")?.addEventListener("submit", (event) => {event.preventDefault();submit(async () => {
    state = await api("POST", path("/messages"), {text:$("#incident-answer").value,revision:state.revision});
  });});
  if (!isPublic) sourceChoices();
}
function projectText() {const p = state?.project || {};return [["개요",p.overview],["기능 명세",p.functional_spec],["데이터 모델",p.data_model],["알려진 문제",p.known_problem]].filter((x) => x[1]).map((x) => `[${x[0]}]\n${x[1]}`).join("\n\n");}

function rubricEditor(rubrics) {
  return `<div id="rubric-editor" class="rubric-editor">${rubrics.map((rubric) => `
    <section class="rubric-card" data-task-id="${esc(rubric.task_id)}">
      <h4>과제 ${esc(rubric.task_id)}</h4>
      ${(rubric.criteria || []).map((criterion) => `<fieldset class="criterion-card" data-criterion-id="${esc(criterion.criterion_id)}">
        <legend>${esc(criterion.criterion_id)}</legend>
        <label class="field">성공 조건
          <textarea data-rubric-field="expected_result" rows="3" required>${esc(criterion.expected_result)}</textarea>
        </label>
        <label class="field">검증 근거
          <textarea data-rubric-field="evidence" rows="3" required placeholder="한 줄에 하나씩 입력하세요. 예: a1의 로그에서 오류 발생 조건을 확인한다.">${esc((criterion.evidence || []).join("\n"))}</textarea>
          <small>자료 ID(a1 등)와 제출물에서 확인할 위치를 함께 적습니다.</small>
        </label>
        <label class="field">부분 점수 기준
          <textarea data-rubric-field="partial_credit" rows="2" required>${esc(criterion.partial_credit)}</textarea>
        </label>
        <label class="field">만점 기준
          <textarea data-rubric-field="full_credit" rows="2" required>${esc(criterion.full_credit)}</textarea>
        </label>
        <label class="field">배점
          <input data-rubric-field="max_points" type="number" min="1" max="100" value="${esc(criterion.max_points)}" required>
        </label>
      </fieldset>`).join("")}
      <p class="rubric-total" data-rubric-total>배점 합계: 0점</p>
    </section>`).join("")}</div>`;
}

function readRubricEditor() {
  return [...document.querySelectorAll(".rubric-card")].map((card) => ({
    task_id: card.dataset.taskId,
    criteria: [...card.querySelectorAll(".criterion-card")].map((criterion) => {
      const value = (name) => criterion.querySelector(`[data-rubric-field="${name}"]`).value.trim();
      return {
        criterion_id: criterion.dataset.criterionId,
        expected_result: value("expected_result"),
        evidence: value("evidence").split("\n").map((line) => line.trim()).filter(Boolean),
        partial_credit: value("partial_credit"),
        full_credit: value("full_credit"),
        max_points: Number(value("max_points")),
      };
    }),
  }));
}

function updateRubricTotals() {
  document.querySelectorAll(".rubric-card").forEach((card) => {
    const total = [...card.querySelectorAll('[data-rubric-field="max_points"]')]
      .reduce((sum, input) => sum + (Number(input.value) || 0), 0);
    const label = card.querySelector("[data-rubric-total]");
    label.textContent = `배점 합계: ${total}점${total === 100 ? "" : " (100점이 되어야 합니다)"}`;
    label.classList.toggle("ok", total === 100);
  });
}
$("#start-form").addEventListener("submit", (event) => {event.preventDefault();submit(async () => {state = await api("POST", "/interviews", {company:$("#company").value,title:$("#title").value});history.replaceState(null,"",`?interview=${encodeURIComponent(state.interview_id)}`);});});
const existing = new URLSearchParams(location.search).get("interview");
if (existing) submit(async () => {state = await api("GET", `/interviews/${encodeURIComponent(existing)}`);});
