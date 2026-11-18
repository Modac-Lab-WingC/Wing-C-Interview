const assert = require('node:assert/strict');
const {test} = require('node:test');
const Flow = require('../../src/task_spec/api/static/interview-flow.js');

test('all nine steps are viewable without changing the processing stage', () => {
  const state = {stage:'incident_review'};
  assert.equal(Flow.steps.length,9);
  assert.equal(Flow.stageStep(state.stage),5);
  for(let step=0;step<9;step++) assert.equal(Flow.canVisit(state,step),true);
  assert.equal(state.stage,'incident_review');
});

test('drafts retain edited values but pick up new generated values when untouched', () => {
  const group={values:{answer:'수정한 기준',note:'예전 생성 내용'},applied:{answer:'생성 기준',note:'예전 생성 내용'}};
  const next=Flow.mergeDraft(group,{answer:'새 기준',note:'새 생성 내용'});
  assert.equal(next.values.answer,'수정한 기준');
  assert.equal(next.values.note,'새 생성 내용');
  assert.equal(Flow.dirty(next),true);
});

test('continuing requires current validation but no reviewer name or acknowledgment', () => {
  const state={stage:'incident_review',incident_source:'known_problem',incident_draft:{},success_answers:{},answer_validation:{passed:false}};
  assert.ok(Flow.blocker(state,5,{}));
  state.answer_validation.passed=true;
  assert.equal(Flow.blocker(state,5,{}),'');
  assert.ok(Flow.blocker(state,6,{competencies:['one','two']}));
  state.incident_confirmation={reviewer:'담당자'};
  assert.equal(Flow.blocker(state,6,{competencies:['one','two']}),'');
});

test('failed first attempt and success criteria keep their required fields', () => {
  const state={stage:'trap_interview',posting_id:'one',incident_missing:['naive_fix','why_naive_fails']};
  assert.ok(Flow.blocker(state,3,{}));
  assert.equal(Flow.blocker(state,3,{'trap-unknown':true}),'');
  state.incident_draft={};state.trap_answers={unknown:true};
  assert.ok(Flow.blocker(state,4,{'success:expected_result':'완료 표시'}));
  assert.equal(Flow.blocker(state,4,Object.fromEntries(['reproduction','expected_result','invariants','verification'].map(key=>['success:'+key,'확인한 내용']))),'');
});


test('prepared public cases skip interview-only inputs without changing the confirmation gate',()=>{
  const state={stage:'incident_review',incident_source:'public_fixed',incident_draft:{}};
  for(const step of [2,3,4]) assert.equal(Flow.nextIndex(state,step),5);
  for(const step of [3,4,5]) assert.equal(Flow.previousIndex(state,step),2);
  for(const step of [3,4]) assert.equal(Flow.blocker(state,step,{}),'');
  assert.equal(Flow.blocker(state,5,{}),'');
});

test('final approval requires question answers without a rubric confirmation',()=>{
  const state={stage:'task_review',spec:{targeted_questions:[{answer:null}]},result_rubrics_confirmed:false};
  const values={'approval-ack':true,approver:'담당자'};
  assert.equal(Flow.taskReviewed(state),false);
  assert.match(Flow.blocker(state,8,values),/기준 답안/);
  state.spec.targeted_questions[0].answer='자료를 근거로 확인한 답';
  assert.equal(Flow.taskReviewed(state),true);
  assert.equal(Flow.blocker(state,8,values),'');
  state.spec.targeted_questions[0].answer=' ';
  assert.equal(Flow.taskReviewed(state),false);
});

test('coding environment and legacy diagnostic drafts have clear recovery gates',()=>{
  const state={stage:'competencies',incident_confirmation:{},spec:null};
  assert.match(Flow.blocker(state,6,{competencies:['one','two'],template_id:''}),/코딩 환경/);
  assert.equal(Flow.blocker(state,6,{competencies:['one','two'],template_id:'backend/java-spring-boot3-jpa'}),'');
  state.spec={common_task:{task_kind:'incident'}};
  assert.match(Flow.blocker(state,7),/다시 생성/);
});
