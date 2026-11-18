// Run with: node --test tests/ui/interview_posting_search.test.cjs
const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const {test} = require('node:test');
const vm = require('node:vm');
const source = readFileSync(new URL('../../src/task_spec/api/static/interviews.js', `file://${__filename}`), 'utf8');
const tick = () => new Promise(resolve => setImmediate(resolve));

function screen(search = '', initialPostings = [], hintCache = new Map()) {
  const nodes = new Map(), timers = new Map(), requests = [], draftRequests = [], initialRequests = [];
  let controls=[], answerHintPanels=[], nextSaveError=null;
  const decode=text=>text.replace(/&lt;/g,'<').replace(/&gt;/g,'>').replace(/&quot;/g,'"').replace(/&#39;/g,"'").replace(/&amp;/g,'&');
  function element() {
    const listeners = new Map(), attrs = new Map();
    return {
      value:'', html:'', textContent:'', placeholder:'', disabled:false, dataset:{}, buttons:[], children:[], type:'text', checked:false, isConnected:true,
      get innerHTML() { return this.html; },
      set innerHTML(value) {
        this.html=value;
        if(this===nodes.get('#content')) {
          controls=[];
          answerHintPanels=[...value.matchAll(/data-answer-hint="([^"]+)"/g)].map(([,id])=>{
            const panel=get(`[data-answer-hint="${id}"]`);
            panel.dataset.answerHint=id;
            panel.querySelector=selector=>get(`${selector}:${id}`);
            return panel;
          });
        }
        if(!value.includes('data-draft=')) return;
        controls=[];
        for(const match of value.matchAll(/<(textarea|input|select)\b([^>]*)(?:>([\s\S]*?)<\/\1>)?/g)) {
          const attrs=match[2], key=attrs.match(/data-draft="([^"]+)"/)?.[1];
          if(!key) continue;
          const id=attrs.match(/id="([^"]+)"/)?.[1], node=get('#'+id);
          node.dataset.draft=key;node.type=attrs.match(/type="([^"]+)"/)?.[1] || match[1];
          node.value=decode(match[1]==='textarea' ? match[3] || '' : attrs.match(/value="([^"]*)"/)?.[1] || '');
          node.checked=attrs.includes(' checked');controls.push(node);
        }
      },
      addEventListener(type, fn) { listeners.set(type, fn); },
      emit(type, event = {}) { return listeners.get(type)?.({preventDefault(){}, ...event}); },
      dispatchEvent(event) { this.emit(event.type); if(event.bubbles) get('#content').emit(event.type,{target:this}); },
      setAttribute(name, value) { attrs.set(name, value); },
      removeAttribute(name) { attrs.delete(name); },
      getAttribute(name) { return attrs.get(name); },
      hasAttribute(name) { return attrs.has(name); },
      matches(selector) { return !!this.dataset.draft && selector.includes(this.dataset.draft.split(':')[0]+':'); },
      scrollIntoView() {},
      querySelector() { return null; },
      querySelectorAll() { return this.buttons; },
      append(...children) { this.children.push(...children); },
      remove() { this.removed = true; },
      focus() { this.focused = true; },
    };
  }
  const get = selector => {
    if(selector==='#content form') selector='#step-form';
    if (!nodes.has(selector)) nodes.set(selector, element());
    return nodes.get(selector);
  };
  let timerId = 0;
  vm.runInNewContext(source, {
    document:{querySelector:get, getElementById:id=>get('#'+id), querySelectorAll:selector => selector==='#content [data-draft]' ? controls : selector==='[data-answer-hint]' ? answerHintPanels : selector.startsWith('#content input,') ? [...controls,...get('#content').children] : [], createElement:element},
    window:{addEventListener(){}, InterviewFlow:require('../../src/task_spec/api/static/interview-flow.js')}, location:{search}, history:{replaceState(){}},
    Event, URL, URLSearchParams, TextDecoder, crypto:require('node:crypto').webcrypto,
    localStorage:{getItem:key=>hintCache.get(key) ?? null,setItem:(key,value)=>hintCache.set(key,value)},
    setTimeout(fn) { const id = ++timerId; timers.set(id, fn); return id; },
    clearTimeout(id) { timers.delete(id); },
    fetch(path, options) {
      if(!search && !initialRequests.length && options.method==='GET' && path.startsWith('/postings?') && new URL(path,'http://local').searchParams.get('q')==='') {
        initialRequests.push(path);
        return Promise.resolve({ok:true,json:async()=>initialPostings});
      }
      if(options.method==='PATCH' && path.endsWith('/drafts')) {
        const body=JSON.parse(options.body);draftRequests.push({path,body});
        if(nextSaveError) {const message=nextSaveError;nextSaveError=null;return Promise.resolve({ok:false,status:409,json:async()=>({error:{message}})});}
        return Promise.resolve({ok:true,json:async()=>({draft_revision:body.draft_revision+1,ui_drafts:body.steps})});
      }
      return new Promise((resolve, reject) => requests.push({
        path, options, reject,
        respond(data, ok = true) { resolve({ok, status:503, json:async () => data}); },
        stream() {
          let controller;
          const body = new ReadableStream({start(value) { controller = value; }});
          resolve({ok:true, body});
          return {
            raw(text) { controller.enqueue(new TextEncoder().encode(text)); },
            event(name, data) { this.raw(`event: ${name}\ndata: ${JSON.stringify(data)}\n\n`); },
            close() { controller.close(); },
          };
        },
      }));
    },
  });
  return {
    get, requests, draftRequests, initialRequests, timers, element,
    failNextSave(message) {nextSaveError=message;},
    navigate(index) {return get('#interview-progress').emit('click',{target:{closest:()=>({dataset:{step:String(index)}})}});},
    edit(selector,text) {const node=get(selector);node.value=text;get('#content').emit('input',{target:node});},
    type(text) { get('#posting-query').value = text; get('#posting-query').emit('input'); },
    runTimers() { const pending = [...timers.values()]; timers.clear(); pending.forEach(fn => fn()); },
  };
}

test('typing searches only the final input; results escape public posting text', async () => {
  const s = screen();
  s.type('스마'); s.type('스마일게이트 백엔드');
  assert.equal(s.requests.length, 0);
  assert.equal(s.timers.size, 1);
  s.runTimers();
  assert.equal(s.requests.length, 1);
  assert.equal(new URL(s.requests[0].path, 'http://local').searchParams.get('q'), '스마일게이트 백엔드');
  s.requests[0].respond([{posting_id:'one', title:'<img src=x>', company:'A&B'}]);
  await tick();
  assert.match(s.get('#posting-results').innerHTML, /&lt;img src=x&gt;/);
  assert.match(s.get('#posting-results').innerHTML, /A&amp;B/);
  assert.match(s.get('#posting-results').innerHTML, /사례 인터뷰 시작/);
  assert.equal(s.get('#posting-search-status').textContent, '검색 결과 1건');
  assert.equal(s.get('#posting-results').getAttribute('aria-busy'), 'false');
});

test('late responses cannot overwrite newer results or the restored full list', async () => {
  const s = screen();
  s.type('old'); s.runTimers();
  s.type('new'); s.runTimers();
  s.requests[1].respond([{posting_id:'new', title:'새 공고'}]); await tick();
  s.requests[0].respond([{posting_id:'old', title:'이전 공고'}]); await tick();
  assert.match(s.get('#posting-results').innerHTML, /새 공고/);
  assert.doesNotMatch(s.get('#posting-results').innerHTML, /이전 공고/);
  s.type('pending'); s.runTimers();
  s.type('   '); s.runTimers();
  s.requests[3].respond([{posting_id:'all',title:'전체 목록의 공고'}]); await tick();
  s.requests[2].reject(new Error('old failure')); await tick();
  assert.match(s.get('#posting-results').innerHTML, /전체 목록의 공고/);
  assert.equal(s.get('#posting-search-status').textContent, '전체 공고 · 1건 표시');
  assert.equal(s.get('#posting-results').getAttribute('aria-busy'), 'false');
});

test('Korean composition waits for completion; Enter searches without a button', () => {
  const s = screen(), query = s.get('#posting-query');
  s.type('스');
  query.emit('compositionstart');
  query.value = '스마일'; query.emit('input', {isComposing:true});
  s.get('#posting-search-form').emit('submit'); s.runTimers();
  assert.equal(s.requests.length, 0);
  query.emit('compositionend');
  assert.equal(s.timers.size, 1);
  s.get('#posting-search-form').emit('submit');
  assert.equal(s.requests.length, 0);
  s.runTimers();
  assert.equal(s.requests.length, 1);
  assert.equal(s.timers.size, 0);
});

test('composition and its commit leave the input and result DOM alone until typing settles', async () => {
  const s = screen(), query = s.get('#posting-query'), results = s.get('#posting-results');
  s.type('기존'); s.runTimers();
  s.requests[0].respond([{posting_id:'one', title:'기존 공고'}]); await tick();
  const previous = results.innerHTML;
  query.emit('compositionstart');
  query.value = '한'; query.emit('input', {isComposing:true});
  assert.equal(results.innerHTML, previous);
  query.emit('compositionend');
  query.emit('input');
  s.get('#posting-search-form').emit('submit');
  assert.equal(results.innerHTML, previous);
  assert.equal(query.value, '한');
  s.runTimers();
  assert.equal(s.requests.length, 2);
  assert.equal(new URL(s.requests[1].path, 'http://local').searchParams.get('q'), '한');
});

test('empty results and search failures offer distinct recovery', async () => {
  const s = screen();
  s.type('없는 공고'); s.runTimers(); s.requests[0].respond([]); await tick();
  assert.equal(s.get('#posting-search-status').textContent, '검색 결과가 없습니다.');
  assert.match(s.get('#posting-results').innerHTML, /새 공고 인터뷰/);
  s.type('retry'); s.runTimers(); s.requests[1].respond({error:{message:'잠시 후 다시 시도'}}, false); await tick();
  assert.match(s.get('#posting-search-status').textContent, /불러오지 못했습니다/);
  assert.equal(s.get('#posting-query').value, 'retry');
  assert.match(s.get('#posting-results').innerHTML, /data-retry-search/);
  s.get('#posting-results').emit('click', {target:{closest:selector => selector === '[data-retry-search]' ? {} : null}});
  assert.equal(s.requests.length, 3);
});

test('opening the page lists postings without typing and more retains earlier cards', async () => {
  const first=Array.from({length:20},(_,i)=>({posting_id:`p${i}`,title:`공고 ${i}`}));
  const s=screen('',first);
  assert.equal(s.initialRequests.length,1);
  await tick();
  assert.match(s.get('#posting-results').innerHTML,/공고 0/);
  assert.match(s.get('#posting-results').innerHTML,/data-more-postings/);
  s.get('#posting-results').emit('click',{target:{closest:selector=>selector==='[data-more-postings]' ? {} : null}});
  assert.equal(new URL(s.requests[0].path,'http://local').searchParams.get('offset'),'20');
  s.requests[0].respond([{posting_id:'last',title:'마지막 공고'}]); await tick();
  assert.match(s.get('#posting-results').innerHTML,/공고 0/);
  assert.match(s.get('#posting-results').innerHTML,/마지막 공고/);
  assert.doesNotMatch(s.get('#posting-results').innerHTML,/data-more-postings/);
  assert.equal(s.get('#posting-search-status').textContent,'전체 공고 · 21건 표시');
});

test('a failed next page retains the list and retry; typing resets pagination', async () => {
  const s=screen('',Array.from({length:20},(_,i)=>({posting_id:`p${i}`,title:`공고 ${i}`})));
  await tick();
  const more={target:{closest:selector=>selector==='[data-more-postings]' ? {} : null}};
  s.get('#posting-results').emit('click',more);
  s.requests[0].reject(new Error('일시 오류')); await tick();
  assert.match(s.get('#posting-results').innerHTML,/공고 0/);
  assert.match(s.get('#posting-results').innerHTML,/data-more-postings/);
  s.type('새 검색어');
  s.get('#posting-results').emit('click',more);
  const params=new URL(s.requests[1].path,'http://local').searchParams;
  assert.equal(params.get('q'),'새 검색어');
  assert.equal(params.get('offset'),'0');
  s.requests[1].respond([{posting_id:'filtered',title:'검색한 공고'}]); await tick();
  assert.match(s.get('#posting-results').innerHTML,/검색한 공고/);
  assert.doesNotMatch(s.get('#posting-results').innerHTML,/공고 0/);
});

test('clicking any part of a posting opens once, restores controls on error, and focuses the next step', async () => {
  const s = screen(), button = s.element(), action = s.element();
  button.dataset.posting = 'posting-1'; button.querySelector = () => action;
  s.get('#posting-results').buttons = [button];
  const event = {target:{closest:selector => selector === '[data-posting]' ? button : null}};
  s.type('다음 검색이 예약된 상태');
  let opening = s.get('#posting-results').emit('click', event);
  s.get('#posting-results').emit('click', event);
  s.runTimers(); await tick();
  assert.equal(s.requests.length, 1);
  assert.deepEqual(JSON.parse(s.requests[0].options.body), {posting_id:'posting-1'});
  assert.equal(s.get('#posting-query').disabled, true);
  assert.equal(button.disabled, true);
  assert.match(action.textContent, /여는 중/);
  s.requests[0].reject(new Error('시작 실패')); await opening;
  assert.equal(button.disabled, false);
  assert.equal(s.get('#posting-query').disabled, false);
  assert.equal(s.get('#status').textContent, '시작 실패');
  assert.match(s.get('#posting-search-status').textContent, /공고를 다시 눌러/);
  opening = s.get('#posting-results').emit('click', event); await tick();
  s.requests[1].respond({interview_id:'example', stage:'incident_interview', revision:1, company:'가상 회사', title:'백엔드'});
  await opening;
  assert.equal(s.get('#start-panel').hidden, true);
  assert.equal(s.get('#session-panel').hidden, false);
  assert.equal(s.get('#current-title').textContent, '사례 인터뷰');
  assert.equal(s.get('#current-title').focused, true);
});

const publicIncident = {
  incident_id:'pub:sw.backend:example', title:'가상 사례', org:'가상 기술 블로그',
  url:'https://example.com/incident', published:'2026-11-16',
  symptom:'요청이 지연됩니다.', root_cause:'자원을 함께 기다립니다.', key_insight:'점유한 자원을 확인합니다.',
  accepted_fixes:['자원 사용을 줄입니다.'], tech:['가상 DB'], notes:'확인할 내용',
};

test('the secondary link opens readable content and attribution; continuing explicitly confirms the case', async () => {
  const s = screen('?interview=example'); await tick();
  s.requests[0].respond({interview_id:'example', stage:'incident_interview', revision:1}); await tick();
  const alternative = s.get('#content').children.at(-1);
  assert.match(alternative.innerHTML, /class="link-btn"/);
  assert.match(alternative.innerHTML, /준비된 사례 보기/);
  assert.doesNotMatch(alternative.innerHTML, /확보하지 못함/);
  s.get('#choose-public').emit('click'); await tick();
  assert.match(s.requests[1].path, /\/incident\/source$/);
  assert.equal(JSON.parse(s.requests[1].options.body).source, 'public_fixed');
  s.requests[1].respond({interview_id:'example', stage:'incident_review', revision:2, incident_source:'public_fixed', incident_draft:publicIncident}); await tick();
  const html = s.get('#content').innerHTML;
  for (const text of ['요청이 지연됩니다.', '자원을 함께 기다립니다.', '가상 기술 블로그', '2026-11-16']) assert.ok(html.includes(text), text);
  assert.match(html, /href="https:\/\/example.com\/incident"/);
  assert.match(html, /rel="noopener noreferrer"/);
  assert.equal(s.requests.length, 2);
  assert.doesNotMatch(html,/case-ack|incident-reviewer|JSON|담당자 확인/);
  assert.equal(s.get('#step-next').disabled,false);
  s.get('#content form').emit('submit'); await tick();
  const body = JSON.parse(s.requests[2].options.body);
  assert.match(s.requests[2].path, /\/incident\/confirm$/);
  assert.deepEqual(body.incident, publicIncident);
  assert.equal('reviewer' in body,false);
  assert.equal(body.revision, 2);
});

test('public case text is escaped and unsafe source URLs are never made clickable', async () => {
  const s = screen('?interview=example'); await tick();
  s.requests[0].respond({interview_id:'example', stage:'incident_review', revision:1, incident_source:'public_fixed', incident_draft:{...publicIncident, title:'<img src=x>', org:'<script>bad</script>', url:'javascript:alert(1)'}}); await tick();
  const html = s.get('#content').innerHTML;
  assert.match(html, /&lt;img src=x&gt;/);
  assert.match(html, /&lt;script&gt;bad&lt;\/script&gt;/);
  assert.doesNotMatch(html, /href="javascript:/);
  assert.match(html, /원문 링크가 없습니다/);
});

test('returning from a public case restores an unsent interview answer', async () => {
  const s = screen('?interview=example'); await tick();
  s.requests[0].respond({interview_id:'example', stage:'incident_interview', revision:1}); await tick();
  s.get('#reply').value = '아직 보내지 않은 가상 사례';
  s.get('#choose-public').emit('click'); await tick();
  s.requests[1].respond({interview_id:'example', stage:'incident_review', revision:2, incident_source:'public_fixed', incident_draft:publicIncident}); await tick();
  s.get('#reply').value = '';
  await s.get('#step-previous').emit('click');
  const returning = s.get('#write-own-incident').emit('click'); await tick();
  assert.equal(JSON.parse(s.requests[2].options.body).source, 'known_problem');
  s.requests[2].respond({interview_id:'example', stage:'incident_interview', revision:3}); await returning;
  assert.equal(s.get('#reply').value, '아직 보내지 않은 가상 사례');
});

test('interview case review keeps validation while omitting signoff and JSON controls', async () => {
  const s = screen('?interview=example'); await tick();
  s.requests[0].respond({interview_id:'example', stage:'incident_review', revision:1, incident_source:'known_problem', incident_draft:{...publicIncident, known_incident_cases:[{case_id:'example', interview_text:'확인한 내용', answer_text:'기준 답안', is_trap:false}]}}); await tick();
  const html = s.get('#content').innerHTML;
  assert.match(html, /기준 답안 검토가 필요합니다/);
  assert.match(html, /수정한 답안 검토/);
  assert.equal(s.get('#step-next').disabled,true);
  assert.match(html, /확인한 내용/);
  assert.match(html, /기준 답안/);
});

test('sending immediately clears the input and shows partial replies before completion', async () => {
  const s = screen('?interview=example'); await tick();
  s.requests[0].respond({interview_id:'example', stage:'incident_interview', revision:1, incident_messages:[]}); await tick();
  s.get('#reply').value = '문서가 완료로 표시되는데 검색되지 않습니다.';
  const sending = s.get('#chat-form').emit('submit');
  assert.equal(s.get('#reply').value, '');
  assert.equal(s.get('#reply').disabled, true);
  const [user, assistant] = s.get('.chat').children;
  assert.match(user.textContent, /검색되지/);
  assert.match(assistant.textContent, /살펴보고/);
  await tick();
  assert.match(s.requests[1].path, /\/messages\/stream$/);
  await tick();
  const body = JSON.parse(s.requests[1].options.body), stream = s.requests[1].stream();
  stream.event('accepted', {text:body.text});
  stream.raw('event: assistant\r\ndata: {"text":"완료 표시와"}\r');
  stream.raw('\n\r\n'); await tick();
  assert.equal(assistant.textContent, '완료 표시와');
  assert.equal(s.get('#reply').disabled, true);
  stream.event('assistant', {text:'완료 표시와 색인 저장 시각을 비교하셨나요?'}); await tick();
  assert.match(assistant.textContent, /색인 저장 시각/);
  stream.event('done', {interview_id:'example', stage:'incident_interview', revision:2, incident_messages:[{role:'user',text:body.text,message_id:body.message_id},{role:'assistant',text:'완료 표시와 색인 저장 시각을 비교하셨나요?'}]});
  stream.close(); await sending;
  assert.match(s.get('#content').innerHTML, /색인 저장 시각/);
  assert.equal(s.get('#reply').disabled, false);
  assert.equal(s.get('#reply').focused, true);
});

test('failed streams restore the answer and reuse its ID when retrying', async () => {
  const s = screen('?interview=example'); await tick();
  s.requests[0].respond({interview_id:'example', stage:'incident_interview', revision:1, incident_messages:[]}); await tick();
  s.get('#reply').value = '가상 답변';
  const sending = s.get('#chat-form').emit('submit');
  await tick();
  const first = JSON.parse(s.requests[1].options.body), stream = s.requests[1].stream();
  stream.event('assistant', {text:'미완성 질문'});
  stream.event('error', {message:'잠시 후 다시 시도해 주세요.'}); stream.close(); await tick();
  s.requests[2].respond({interview_id:'example', stage:'incident_interview', revision:1, incident_messages:[]}); await sending;
  assert.equal(s.get('#reply').value, '가상 답변');
  assert.equal(s.get('#reply').disabled, false);
  assert.match(s.get('.chat').children.at(-1).className, /failed/);
  assert.doesNotMatch(s.get('.chat').children.at(-1).textContent, /미완성/);
  const retry = s.get('#chat-form').emit('submit');
  await tick();
  assert.equal(JSON.parse(s.requests[3].options.body).message_id, first.message_id);
  s.requests[3].respond({error:{message:'요청 거절'}}, false); await retry;
});

test('completed case chat sends the user to the separate first-response form',async()=>{
  const s=screen('?interview=example&step=3');await tick();
  s.requests[0].respond({
    interview_id:'example',stage:'trap_interview',revision:1,
    incident_messages:[
      {role:'user',text:'기록한 사례'},
      {role:'assistant',text:'처음에는 어떤 대응을 시도했나요? 결과와 해결되지 않은 이유를 알려주세요. 확인한 실패 시도가 없으면 그렇게 선택해 주세요.'},
    ],
    ui_drafts:{'3':{values:{reply:'저장된 임시 답변'},applied:{reply:''}}},
  });await tick();
  assert.match(s.get('#content').innerHTML,/다음을 눌러 처음 시도한 대응을 기록/);
  assert.match(s.get('#content').innerHTML,/기록한 사례/);
  assert.match(s.get('#content').innerHTML,/저장된 임시 답변/);
  assert.doesNotMatch(s.get('#content').innerHTML,/결과와 해결되지 않은 이유를 알려주세요|보내기/);
  assert.equal(s.get('#step-next').disabled,false);
  await s.navigate(3);
  assert.equal(s.get('#current-title').textContent,'처음 시도한 대응');
  assert.match(s.get('#content').innerHTML,/처음 시도한 조치/);
});

test('a connection lost after saving reconciles the server message without resending', async () => {
  const s = screen('?interview=example'); await tick();
  s.requests[0].respond({interview_id:'example', stage:'incident_interview', revision:1, incident_messages:[]}); await tick();
  s.get('#reply').value = '가상 답변';
  const sending = s.get('#chat-form').emit('submit');
  await tick();
  const body = JSON.parse(s.requests[1].options.body), stream = s.requests[1].stream();
  stream.event('accepted', {text:body.text}); stream.close(); await tick();
  s.requests[2].respond({interview_id:'example', stage:'incident_interview', revision:2, incident_messages:[{role:'user', text:body.text, message_id:body.message_id},{role:'assistant',text:'확인한 기록은 무엇인가요?'}]}); await sending;
  assert.match(s.get('#content').innerHTML, /확인한 기록/);
  assert.equal(s.requests.length, 3);
  assert.equal(s.get('#reply').value, '');
});


test('progress navigation saves edits, keeps earlier and future views readable, and never starts generation', async()=>{
  const s=screen('?interview=example&step=4');await tick();
  const canonical={interview_id:'example',stage:'incident_review',revision:8,posting_id:'existing',trap_answers:{attempted_fix:'기존 조치',observed_result:'기존 결과',why_failed:'기존 근거'}};
  s.requests[0].respond(canonical);await tick();
  s.edit('#trap-attempt','수정한 조치');
  await s.navigate(8);
  assert.equal(s.get('#current-title').textContent,'최종 승인');
  assert.equal(s.get('#step-next').disabled,true);
  assert.match(s.get('#step-hint').textContent,/처음 시도한 대응에 수정/);
  assert.equal(s.draftRequests.at(-1).body.steps['4'].values['trap-attempt'],'수정한 조치');
  await s.navigate(3);
  assert.equal(s.get('#trap-attempt').value,'수정한 조치');
  assert.equal(s.requests.length,1,'view navigation must not call processing endpoints');
  const refreshed=screen('?interview=example&step=4');await tick();
  refreshed.requests[0].respond({...canonical,ui_drafts:s.draftRequests.at(-1).body.steps,draft_revision:s.draftRequests.at(-1).body.draft_revision+1});await tick();
  assert.equal(refreshed.get('#trap-attempt').value,'수정한 조치');
});

test('a failed save blocks navigation, preserves text, and offers a successful retry', async()=>{
  const s=screen('?interview=example&step=4');await tick();
  s.requests[0].respond({interview_id:'example',stage:'trap_interview',revision:1,posting_id:'existing'});await tick();
  s.edit('#trap-attempt','저장할 조치');s.failNextSave('다른 화면에서 변경됐습니다');
  await s.navigate(4);
  assert.equal(s.get('#current-title').textContent,'처음 시도한 대응');
  assert.equal(s.get('#trap-attempt').value,'저장할 조치');
  assert.equal(s.get('#retry-save').hidden,false);
  assert.match(s.get('#status').textContent,/다른 화면/);
  await s.navigate(4);
  assert.equal(s.get('#current-title').textContent,'성공 기준');
  assert.equal(s.get('#retry-save').hidden,true);
  assert.equal(s.draftRequests.at(-1).body.steps['4'].values['trap-attempt'],'저장할 조치');
});

test('IME edits retain the mounted composer and only save after composition finishes', async()=>{
  const s=screen('?interview=example&step=3');await tick();
  s.requests[0].respond({interview_id:'example',stage:'incident_interview',revision:1,posting_id:'existing'});await tick();
  const html=s.get('#content').innerHTML, saves=s.draftRequests.length, target=s.get('#reply');
  s.get('#content').emit('compositionstart');target.value='관찰';
  s.get('#content').emit('input',{target,isComposing:true});s.runTimers();await tick();
  assert.equal(s.draftRequests.length,saves);assert.equal(s.get('#content').innerHTML,html);
  s.get('#content').emit('compositionend',{target});s.runTimers();await tick();
  assert.equal(s.draftRequests.at(-1).body.steps['3'].values.reply,'관찰');
});


test('imported posting text shows recruiter section names while preserving unsaved edits',async()=>{
  const s=screen('?interview=example&step=2');await tick();
  s.requests[0].respond({interview_id:'example',stage:'incident_interview',revision:1,posting_id:'existing',jd_text:'[duties] API 운영\n[preferred] RAG 경험\n[required] Python 개발'});await tick();
  assert.equal(s.get('#jd').value,'담당 업무\n- API 운영\n\n자격 요건\n- Python 개발\n\n우대 사항\n- RAG 경험');
  s.edit('#jd',s.get('#jd').value+'\n추가 맥락');await s.navigate(2);await s.navigate(1);
  assert.match(s.get('#jd').value,/추가 맥락$/);
  assert.equal(s.requests.length,1);
});


test('retrying posting confirmation reuses a current classification instead of getting stuck in the JD stage',async()=>{
  const s=screen('?interview=example&step=2');await tick();
  s.requests[0].respond({interview_id:'example',stage:'posting_review',revision:1,jd_text:'API 운영과 장애 분석 업무를 담당합니다.',suggestion:{suggestion_id:'s1',sub_candidates:[{id:'sw.backend',label:'백엔드'}],industry_candidates:[{id:'game',label:'게임'}]}});await tick();
  s.requests[1].respond({subs:[{id:'sw.backend'}],industries:[{id:'game'}]});await tick();
  s.get('#sub').value='sw.backend';s.get('#industry').value='game';s.get('#reviewer').value='가상 확인자';
  s.get('#step-form').emit('submit');await tick();
  assert.match(s.requests[2].path,/\/posting$/);
  s.requests[2].respond({error:{message:'공고 등록 실패'}},false);await tick();
  assert.equal(s.get('#reviewer').value,'가상 확인자');
  s.get('#step-form').emit('submit');await tick();
  assert.match(s.requests[3].path,/\/posting$/);
  assert.equal(JSON.parse(s.requests[3].options.body).suggestion_id,'s1');
  s.requests[3].respond({interview_id:'example',stage:'project',revision:2,posting_id:'new',jd_text:'API 운영과 장애 분석 업무를 담당합니다.'});await tick();
  assert.equal(s.get('#current-title').textContent,'사례 인터뷰');
});


test('old signoff drafts are removed while selected competencies are retained',async()=>{
  const s=screen('?interview=example&step=3');await tick();
  s.requests[0].respond({interview_id:'example',stage:'incident_review',revision:1,incident_confirmation:{reviewer:'가상 담당자'},competency_ids:['one','two'],incident_messages:[],ui_drafts:{'6':{values:{'case-reviewer':'가상 담당자','case-ack':true},applied:{'case-reviewer':'가상 담당자','case-ack':true}}}});await tick();
  s.get('#choose-public').emit('click');await tick();
  s.requests[1].respond({interview_id:'example',stage:'incident_review',revision:2,incident_source:'public_fixed',incident_draft:publicIncident,incident_confirmation:null,competency_ids:[]});await tick();
  assert.doesNotMatch(s.get('#content').innerHTML,/case-ack|incident-reviewer|JSON/);
  assert.equal(s.get('#step-next').disabled,false);
  assert.equal('case-reviewer' in s.draftRequests.at(-1).body.steps['6'].values,false);
  assert.equal('case-ack' in s.draftRequests.at(-1).body.steps['6'].applied,false);
  assert.deepEqual(s.draftRequests.at(-1).body.steps['7'].values.competencies,['one','two']);
});

test('task review retains edited answers and advances without rubric inputs or requests',async()=>{
  const s=screen('?interview=example&step=8');await tick();
  const canonical={interview_id:'example',stage:'task_review',revision:1,spec:{
    common_task:{task_kind:'feature',template_id:'backend/java-spring-boot3-jpa',title:'가상 과제',scenario:'가상 상황',deliverables:[],artifacts:[]},extension_slots:[],
    general_questions:[],targeted_questions:[{question_id:'q1',question:'확인 질문',answer:'기존 답'}],
  },ui_drafts:{'8':{values:{'answer:q1':'편집한 답','rubric:0:0:max_points':'40'},applied:{'answer:q1':'기존 답','rubric:0:0:max_points':'100'}}}};
  s.requests[0].respond(canonical);await tick();
  assert.equal(s.get('#answer-q1').value,'편집한 답');
  assert.doesNotMatch(s.get('#content').innerHTML,/결과 평가 기준|배점|rubric-/);
  s.get('#step-form').emit('submit');await tick();
  assert.match(s.requests[1].path,/\/answers$/);
  assert.equal(JSON.parse(s.requests[1].options.body).answers.q1,'편집한 답');
  s.requests[1].respond({...canonical,revision:2,spec:{...canonical.spec,targeted_questions:[{question_id:'q1',question:'확인 질문',answer:'편집한 답'}]}});await tick();
  assert.equal(s.get('#current-title').textContent,'최종 승인');
  assert.equal(s.requests.length,2);
  const saved=s.draftRequests.at(-1).body.steps['8'];
  assert.equal(saved.values['answer:q1'],'편집한 답');
  assert.equal('rubric:0:0:max_points' in saved.values,false);
  assert.equal('rubric:0:0:max_points' in saved.applied,false);
});

test('task review keeps generated general questions out of editable drafts and question updates',async()=>{
  const s=screen('?interview=example&step=8');await tick();
  const general=[{question:'원인을 어떻게 찾나요?',artifact_ids:['a1']},{question:'어떤 자료를 먼저 봐야 하나요?',artifact_ids:['a2']}];
  const targeted=[{question_id:'q1',question:'확인 질문',answer:'기준 답안'}];
  const canonical={interview_id:'example',stage:'task_review',revision:1,spec:{
    common_task:{task_kind:'feature',template_id:'backend/java-spring-boot3-jpa'},extension_slots:[],
    general_questions:general,targeted_questions:targeted,
  },ui_drafts:{'8':{values:{'general:0':'저장 전 문구'},applied:{'general:0':general[0].question}}}};
  s.requests[0].respond(canonical);await tick();
  assert.doesNotMatch(s.get('#content').innerHTML,/<h3>기본 질문<\/h3>|data-draft="general:/);
  const draft=s.draftRequests.at(-1).body.steps['8'];
  assert.equal('general:0' in draft.values,false);
  assert.equal('general:0' in draft.applied,false);

  s.edit('#question-q1','수정한 심화 질문');
  s.get('#step-form').emit('submit');await tick();
  assert.match(s.requests[1].path,/\/revise$/);
  const update=JSON.parse(s.requests[1].options.body);
  assert.equal('general_questions' in update,false);
  assert.equal(update.targeted_questions[0].question,'수정한 심화 질문');
  const revised={...canonical,revision:2,spec:{...canonical.spec,targeted_questions:[{...update.targeted_questions[0],answer:null}]}};
  s.requests[1].respond(revised);await tick();
  assert.match(s.requests[2].path,/\/answers$/);
  assert.deepEqual(JSON.parse(s.requests[2].options.body).answers,{q1:'기준 답안'});
  s.requests[2].respond({...revised,revision:3,spec:{...revised.spec,targeted_questions:update.targeted_questions}});await tick();
  assert.equal(s.get('#current-title').textContent,'최종 승인');
});

test('opening a coding task loads automatic hints that Tab accepts only in a blank answer',async()=>{
  const oldKey='interview-answer-hint:v1:'+JSON.stringify(['example','ct-example','q1',null,'확인 질문']);
  const cache=new Map([[oldKey,'자료 a2를 확인해 주세요.']]);
  const url='?interview=example&step=8';
  const s=screen(url,[],cache);await tick();
  const canonical={interview_id:'example',stage:'task_review',revision:1,spec:{
    common_task:{task_id:'ct-example',task_kind:'feature'},extension_slots:[],general_questions:[],
    targeted_questions:[{question_id:'q1',question:'확인 질문',answer:null}],
  }};
  s.requests[0].respond(canonical);await tick();
  const answer=s.get('#answer-q1');
  const tab=options=>{
    let accepted=false;
    answer.emit('keydown',{key:'Tab',preventDefault(){accepted=true;},...options});
    return accepted;
  };
  assert.match(s.requests[1].path,/\/answers\/q1\/draft$/);
  assert.equal(answer.placeholder,'');
  assert.doesNotMatch(s.get('#content').innerHTML,/초안 받기/);
  assert.equal(answer.disabled,false);
  assert.equal(tab(),false);
  answer.emit('focus');
  assert.equal(s.requests.length,2);
  s.requests[1].respond({answer:'자료 (A4)를 확인해 주세요.'});await tick();
  assert.equal(answer.placeholder,'');
  assert.equal(tab(),false);
  answer.emit('focus');
  assert.equal(s.requests.length,3);
  s.requests[2].respond({answer:'검토할 답변'});await tick();
  assert.equal(answer.placeholder,'검토할 답변');
  assert.equal(answer.value,'');
  assert.equal(tab({shiftKey:true}),false);
  answer.value='직접 작성';
  answer.dispatchEvent(new Event('input',{bubbles:true}));
  assert.equal(tab(),false);
  assert.equal(answer.value,'직접 작성');
  answer.value='';
  answer.dispatchEvent(new Event('input',{bubbles:true}));
  assert.equal(tab(),true);
  assert.equal(answer.value,'검토할 답변');
  assert.equal(tab(),false);
  s.runTimers();await tick();
  assert.equal(s.draftRequests.at(-1).body.steps['8'].values['answer:q1'],'검토할 답변');
  assert.equal(s.requests.length,3);

  const reloaded=screen(url,[],cache);await tick();
  reloaded.requests[0].respond({...canonical,revision:2});await tick();
  assert.equal(reloaded.get('#answer-q1').placeholder,'검토할 답변');
  assert.equal(reloaded.get('#answer-q1').value,'');
  assert.equal(reloaded.requests.length,1);

  const regenerated=screen(url,[],cache);await tick();
  regenerated.requests[0].respond({
    ...canonical,spec:{...canonical.spec,common_task:{...canonical.spec.common_task,task_id:'ct-new'}},
  });await tick();
  assert.match(regenerated.requests[1].path,/\/answers\/q1\/draft$/);
});

test('approved coding specs request the existing build queue explicitly',async()=>{
  const s=screen('?interview=example&step=9');await tick();
  s.requests[0].respond({interview_id:'example',stage:'approved',revision:7,competency_ids:[],spec:{
    common_task:{task_kind:'feature',template_id:'backend/java-spring-boot3-jpa',title:'문서 등록 API'},
    extension_slots:[],general_questions:[],targeted_questions:[{question_id:'q1',question:'질문',answer:'확인한 답'}],
  }});await tick();
  const button=s.get('#content').children.at(-1);
  assert.equal(button.textContent,'코딩 과제 생성');
  assert.equal(button.disabled,false);
  button.emit('click');await tick();
  assert.match(s.requests[1].path,/\/interviews\/example\/builds$/);
  assert.equal(JSON.parse(s.requests[1].options.body).revision,7);
  assert.equal(button.disabled,true);
  s.requests[1].respond({error:{message:'빌더 연결 실패'}},false);await tick();
  assert.equal(button.disabled,false);
  assert.match(s.get('#status').textContent,/빌더 연결 실패/);
});

test('legacy diagnostic drafts link back to the coding environment selection',async()=>{
  const s=screen('?interview=example&step=8');await tick();
  s.requests[0].respond({interview_id:'example',stage:'task_review',revision:1,posting_id:'existing',incident_confirmation:{},spec:{common_task:{task_kind:'incident'},extension_slots:[],general_questions:[],targeted_questions:[]}});await tick();
  const button=s.get('#content').children.at(-1);
  assert.equal(button.textContent,'코딩 과제 생성으로 이동');
  await button.emit('click');await tick();
  assert.equal(s.get('#current-title').textContent,'평가 역량');
  assert.match(s.requests[1].path,/\/competencies$/);
  assert.equal(s.requests[1].options.method,'GET');
});


test('review puts the problem, success criteria and trap evidence before optional editing and technical checks',async()=>{
  const s=screen('?interview=example&step=6');await tick();
  const record={passed:true,checks:[],claims:[],probes:[],issues:[],sources:[]};
  s.requests[0].respond({interview_id:'example',stage:'incident_review',revision:8,incident_source:'known_problem',answer_validation:record,incident_draft:{...publicIncident,known_incident_cases:[{case_id:'normal',interview_text:'실제로 확인한 내용',answer_text:'[성공 기준]\n성공한 항목만 한 번 반영\n[확인 방법]\n저장 결과 대조',is_trap:false},{case_id:'trap',interview_text:'처음에는 전체 재시도',answer_text:'[실패 근거]\n이미 저장된 항목도 두 번 들어감 <script>bad</script>',is_trap:true}]}});await tick();
  const html=s.get('#content').innerHTML;
  for(const text of ['문제와 원인','해결 방법과 성공 기준','첫 대응이 해결하지 못한 이유','성공한 항목만 한 번 반영','이미 저장된 항목도 두 번 들어감']) assert.ok(html.includes(text),text);
  assert.ok(html.indexOf('문제와 원인')<html.indexOf('해결 방법과 성공 기준'));
  assert.ok(html.indexOf('첫 대응이 해결하지 못한 이유')<html.indexOf('사례·답안 수정'));
  assert.match(html,/&lt;script&gt;bad&lt;\/script&gt;/);
  assert.doesNotMatch(html,/JSON|case-ack|incident-reviewer|담당자 확인|<script>/);
  assert.equal(s.get('#step-next').disabled,false);
  s.edit('#case-answer-normal','수정한 성공 기준');
  assert.equal(s.get('#step-next').disabled,true);
  assert.equal(s.get('#validate-incident').hidden,false);
});


test('unconfirmed first attempts are labeled hypothetical rather than presented as interview facts',async()=>{
  const s=screen('?interview=example&step=6');await tick();
  s.requests[0].respond({interview_id:'example',stage:'incident_review',revision:1,incident_source:'known_problem',trap_answers:{unknown:true},incident_draft:{...publicIncident,naive_fix:'전체 다시 보내기',why_naive_fails:'성공한 작업도 중복됨',known_incident_cases:[{case_id:'normal',interview_text:'확인된 증상',answer_text:'성공한 작업만 삭제',is_trap:false}]}});await tick();
  const document=s.get('#content').innerHTML.split('class="review-editor"')[0];
  assert.match(document,/가상 대응을 판단하는 기준/);
  assert.match(document,/실패한 첫 시도는 인터뷰에서 확인하지 못했습니다/);
  assert.match(document,/사례를 바탕으로 정리한 가상 대응/);
  assert.doesNotMatch(document,/첫 대응이 해결하지 못한 이유/);
});
