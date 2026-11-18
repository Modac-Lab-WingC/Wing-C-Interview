const assert = require('node:assert/strict');
const {test} = require('node:test');
const Trace = require('../../src/task_spec/api/static/interview-success-trace.js');

test('shows source and actual test runs without turning naive success into a failure', () => {
  const html = Trace.render({source_current:true,common_id:'ct-one',linked:true,can_link:true,conditions:[{
    text:'정상 문서를 보존한다',status:'pass',coverage:'full',reason:'정상 문서 보호 검사',
    evidence:[{text:'담당자가 확인한 원문'}],acceptances:[{text:'정상 검색 결과 유지'}],
    tests:[{kind:'hidden',text:'정상 문서의 검색을 대조',runs:[
      {label:'허용 해법 1',role:'accepted',status:'pass',total:1,passed:1},
      {label:'잘못된 구현',role:'naive',status:'pass',total:1,passed:1},
    ]}],
  }]});
  assert.match(html,/담당자가 확인한 원문/);
  assert.match(html,/실제 검사 결과 1개/);
  assert.match(html,/허용 해법 통과/);
  assert.match(html,/잘못된 구현/);
  assert.doesNotMatch(html,/허용 해법에서 실패/);
});

test('missing records stay explicit and untrusted source and reason text is escaped', () => {
  const html=Trace.render({source_current:true,conditions:[{
    text:'<img onerror=alert(1)>',status:'incomplete',coverage:'partial',
    reason:'<script>danger</script>',evidence:[{text:'<b>원문</b>'}],acceptances:[],tests:[],
  }]});
  assert.match(html,/기준별 실행 기록 부족/);
  assert.match(html,/조건 전체의 충족을 판단할 수 없습니다/);
  assert.match(html,/&lt;img/);
  assert.doesNotMatch(html,/<script>|<img |<b>/);
  assert.match(Trace.stale(),/수정한 답안을 검토/);
});
