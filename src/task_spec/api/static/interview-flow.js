/* 단계 이동은 화면 상태다. 생성·검증·승인은 기존 서버 API가 결정한다. */
(function (factory) {
  if (typeof module !== "undefined" && module.exports) module.exports = factory();
  else window.InterviewFlow = factory();
})(function () {
  "use strict";
  const steps = [
    {title:"채용 방향", description:"이번 채용에서 확인할 업무와 역량을 정리하세요.", stages:["brief"]},
    {title:"공고 확인", description:"선택한 공고와 이번 채용의 맥락을 확인하세요.", stages:["jd_review","posting_review"]},
    {title:"사례 인터뷰", description:"실제로 겪은 문제를 설명하면 필요한 내용을 이어서 질문합니다.", stages:["project","scope_interview","incident_interview"]},
    {title:"처음 시도한 대응", description:"같은 문제에서 먼저 시도했지만 해결되지 않았던 대응을 기록하세요.", stages:["trap_interview"]},
    {title:"성공 기준", description:"어떤 결과를 확인하면 해결됐다고 판단할 수 있는지 정리하세요.", stages:["success_interview"]},
    {title:"사례·답안 확인", description:"문제와 해결 기준, 잘못된 대응을 구분할 근거를 검토하세요.", stages:["incident_review"]},
    {title:"평가 역량", description:"이 과제로 확인할 역량을 2~3개 선택하세요.", stages:["competencies"]},
    {title:"과제 검토", description:"지원자가 풀 과제와 질문·기준 답안을 확인하세요.", stages:["task_review"]},
    {title:"최종 승인", description:"전체 내용을 확인하고 평가팀에 전달할 판본을 승인하세요.", stages:["approved"]},
  ];
  const same = (a,b) => JSON.stringify(a) === JSON.stringify(b);
  const clone = value => JSON.parse(JSON.stringify(value));
  const stageStep = stage => Math.max(0,steps.findIndex(step=>step.stages.includes(stage)));
  const canVisit = (state,index) => !!state && Number.isInteger(index) && index>=0 && index<9 && (state.stage!=="scope_interview" || index===2);
  const dirty = draft => !!draft && !same(draft.values,draft.applied);
  function mergeDraft(draft,defaults) {
    if(!draft) return {values:clone(defaults),applied:clone(defaults)};
    const values={...defaults,...draft.values}, applied={...defaults,...draft.applied};
    for(const [key,value] of Object.entries(defaults)) {
      if(!(key in draft.values) || same(draft.values[key],draft.applied[key])) values[key]=clone(value);
      applied[key]=clone(value);
    }
    return {values,applied};
  }
  const taskReviewed = state => !!state?.spec?.targeted_questions?.length && state.spec.targeted_questions.every(question=>!!question.answer?.trim());
  function coreReady(state) {
    return state.incident_source==="public_fixed" || !!state.incident_draft || !!state.trap_answers || stageStep(state.stage)>=3 ||
      (!!Object.keys(state.incident_evidence || {}).length && !(state.incident_missing || []).some(key=>["symptom","root_cause","accepted_fixes","conditions"].includes(key)));
  }
  function nextIndex(state,index) { return state.incident_source==="public_fixed" && [2,3,4].includes(index) ? 5 : Math.min(8,index+1); }
  function previousIndex(state,index) { return state.incident_source==="public_fixed" && [3,4,5].includes(index) ? 2 : Math.max(0,index-1); }
  function blocker(state,index,values={},edited=false) {
    if(!state) return "공고를 먼저 선택해 주세요.";
    if(state.stage==="approved") return index===8 ? "승인 완료" : "";
    if(state.incident_source==="public_fixed" && [3,4].includes(index)) return "";
    if(index===0 && !state.posting_id && ["purpose","responsibilities","requirements"].some(key=>!values[key]?.trim())) return "채용 목적·담당 업무·필요 역량을 입력해 주세요.";
    if(index===1) {
      if(!state.posting_id && state.stage==="brief") return "채용 방향에서 채용 목적·담당 업무·필요 역량을 먼저 정리해 주세요.";
      if(!values.jd?.trim()) return "채용 방향을 입력하면 공고 초안이 준비됩니다.";
      if(!state.posting_id && (!values.sub || !values.industry || !values.reviewer?.trim())) return "직군·업종과 확인자 이름을 입력해 주세요.";
    }
    if(index===2 && state.stage==="scope_interview") return "과제 범위 질문에 답하면 사례 인터뷰를 이어갈 수 있습니다.";
    if(index===2 && !coreReady(state) && !(edited && values["case-story"]?.trim())) return "대화에서 증상·발생 조건·원인·조치를 확인하면 다음으로 이동할 수 있습니다.";
    if(index===2 && state.stage!=="trap_interview" && values.reply?.trim()) return "작성 중인 답변을 대화로 보내 주세요.";
    if(index===3) {
      if(!coreReady(state)) return "사례 인터뷰를 먼저 완료해 주세요.";
      if(!values["trap-unknown"] && ["trap-attempt","trap-result","trap-reason"].some(key=>!values[key]?.trim())) return "처음 시도한 대응·결과·판단 근거를 입력해 주세요.";
    }
    if(index===4) {
      if(!state.incident_draft || !state.trap_answers) return "사례와 처음 시도한 대응을 먼저 확인해 주세요.";
      if(["reproduction","expected_result","invariants","verification"].some(key=>!values[`success:${key}`]?.trim())) return "재현 조건·기대 결과·지켜야 할 조건·검증 방법을 입력해 주세요.";
      for(const question of state.answer_questions || []) if(!values[`clarification:${question.question_id}`]?.trim()) return "추가로 확인할 내용에 답해 주세요.";
    }
    if(index===5) {
      if(!state.incident_draft) return "사례 인터뷰를 먼저 완료해 주세요.";
      if(state.answer_questions?.length) return "성공 기준에서 추가 질문에 답해 주세요.";
      if(state.incident_source!=="public_fixed" && (!state.answer_validation?.passed || edited)) return edited ? "수정한 답안을 검토한 뒤 다음으로 진행해 주세요." : "기준 답안 검토를 완료해 주세요.";
    }
    if(index===6) {
      if(!state.incident_confirmation) return "사례·답안 확인을 먼저 완료해 주세요.";
      if(values.template_id==="") return "코딩 환경을 선택해 주세요.";
      if(!Array.isArray(values.competencies) || values.competencies.length<2 || values.competencies.length>3) return "평가할 역량을 2~3개 선택해 주세요.";
    }
    if(index>=7 && !state.spec) return "평가 역량을 선택한 뒤 과제를 생성해 주세요.";
    if(index>=7 && state.spec?.common_task?.task_kind==="incident") return "평가 역량 단계에서 코딩 과제를 다시 생성해 주세요.";
    if(index===8) {
      if(!taskReviewed(state)) return "과제 검토에서 심화 질문의 기준 답안을 입력해 주세요.";
      if(!values["approval-ack"] || !values.approver?.trim()) return "최종 확인에 체크하고 승인자 이름을 입력해 주세요.";
    }
    return "";
  }
  return {steps,stageStep,canVisit,dirty,mergeDraft,taskReviewed,coreReady,nextIndex,previousIndex,blocker};
});
