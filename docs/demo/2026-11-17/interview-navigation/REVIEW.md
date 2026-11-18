# AI SLOP CLEANUP REPORT

Scope: 채용 담당자 인터뷰의 9단계 탐색·입력 보존·검토 화면. 통합 작업 트리 `feature/interview-materials-integration`에서 작업했다.

Behavior Lock: 변경 전 공고 검색·한글 조합·스트리밍·공개 사례 출처·담당자 확인 테스트 13개를 실행했다. 단계 정책과 임시 저장 API 회귀 테스트를 추가한 뒤 화면을 정리했다.

Cleanup Plan: 중복 수정 메뉴/모달과 UP NEXT 보조 패널 제거 → 이동과 업무 처리 분리 → 저장 상태·실패 안내 → 검토 문서와 입력 컴포넌트 정리 → 실제 브라우저·DB 검증. 범위는 인터뷰 화면, 단계 정책, UI 경로 허용 목록, 입력 저장소/API 및 관련 테스트다. 공고 절 이름의 자연스러운 띄어쓰기도 기존 입력 검증에서 허용했다.

Fallback Findings: 스트림 단절 후 메시지 ID 대조와 재시도, 잘못된 출처 URL의 클릭 방지는 외부 경계에 근거한 fail-safe로 유지했다. 서버 저장 실패를 브라우저 영구 저장소나 성공 표시로 숨기는 경로는 추가하지 않았다. 별도 아키텍처 합의가 필요한 모호한 fallback은 발견하지 않았다.

## 구현 결과

- 상단 9단계를 모두 버튼으로 제공한다. 완료한 단계와 미래 단계도 열 수 있고, 해당 단계의 입력과 선행 조건을 볼 수 있다.
- 하단 이전·다음 위치를 고정했다. 진행할 수 없는 이유와 다음 목적지를 같은 위치에 표시한다. 최종 단계에서는 별도의 확인과 승인자 입력 후에만 승인할 수 있다.
- 단계 이동은 생성·검증·승인을 실행하지 않는다. 업무 처리와 화면에서 보고 있는 단계를 분리했다.
- 단계별 입력은 서버의 `ui_drafts`와 `draft_revision`에 저장한다. 업무 처리용 `state`·`revision`과 별도이므로 긴 LLM 요청이 끝나도 작성 중인 입력을 덮어쓰지 않는다.
- 이동 전 저장을 기다리고, 650ms 입력 유휴 후 자동 저장한다. 새로고침 시 서버의 입력을 복원하며 URL도 현재 화면 단계와 맞춘다. 한글 조합 중에는 저장/DOM 교체를 미룬다.
- 이전 단계에서 수정한 내용이 있으면 후속 처리 전에 해당 단계에서 반영하도록 안내한다. 본문을 바꾸면 사례 확인 체크를 해제하고 재검증을 요구한다. 과제 답안·배점을 수정하면 검토 단계에서 저장해야 승인으로 이어진다.
- 공개 사례의 처음 대응·성공 기준 단계는 ‘해당 없음’으로 표시한다. 원문·사례 확인과 담당자 확인은 그대로 유지한다.
- 공고 분류 후 등록에 실패하면 기존 분류 결과로 재시도한다. 공고 내용을 수정한 경우에는 다시 분류하도록 서버 상태를 돌린다.
- 사례 JSON의 네 필드와 후보자 제공 계약은 변경하지 않았다. 임시 저장은 별도의 어드민 작업 데이터다.

## UI/Design Findings

- 반복되는 제목·설명·수정 버튼·맥락 카드·내부 JSON 중심 배치를 줄였다.
- 공고/저장 상태 → 진행 단계 → 단계 제목/내용 → 이전·다음의 일관된 순서로 배치했다.
- 검증 항목은 결과부터 보여 주고 상세 이유·원문 근거는 펼쳐서 읽는다. 실제 시스템 실행 시험과 LLM의 근거 대조를 구분한다.
- 질문·기준 답안·기대 결과·부분 점수·만점 조건·근거·배점을 일반 폼으로 편집한다. 전체 JSON은 접힌 보조 정보다. 지원자 제공 자료와 추가 과제도 문서 형식으로 확인할 수 있다.
- 공고의 내부 section 태그는 담당 업무·자격 요건·우대 사항으로 표시하고, 최종 확인에서는 역량 이름을 표시한다.
- 기존 app.css의 공용 밝은/어두운 테마 토큰을 사용한다. 새 색상 시스템, 외부 폰트, 그림자·그라데이션·장식 배지는 추가하지 않았다.
- 주요 입력 본문 14px, 주요 버튼 높이 48px. 진행 단계 번호·완료 상태와 보조 메타 정보는 밀도에 맞춰 11–13px를 유지한다.
- 상단 단계는 키보드로 접근 가능하며 현재 단계는 aria-current로 표시한다. 저장 상태는 live region이다. 이동 후 제목으로 초점을 옮긴다.
- 1366×1000 및 390×844 뷰포트에서 확인했다. 모바일의 문서 폭 375px/뷰포트 390px로 가로 넘침이 없고, 이전·다음 버튼 높이는 48px다. 진행 막대만 가로 탐색하며 현재 단계를 가운데로 보정한다.

## Passes Completed

1. Dead code deletion: 기존 수정 모달, 중복 수정 메뉴, 사이드바, UP NEXT 카드, 단계별 중복 주 버튼 제거.
2. Duplicate removal: 공고 초안 생성의 서버 호출을 공통 함수로 재사용하고, 단계 이동/저장/오류 표시를 한 경로로 정리.
3. Naming/error handling: 단계·저장·선행 조건을 구체적인 한국어로 표시. 저장 충돌 시 이동을 막고 작성 내용을 화면에 유지. 재시도 성공 시 이전 저장 오류 표시 제거.
4. Test reinforcement: 단계 왕복·새로고침·IME·저장 실패·동시 DB 저장·공고 등록 재시도·승인 선행 조건 보강.

## Quality Gates

| 항목 | 결과 |
| --- | --- |
| Node UI/단계 테스트 | PASS — 24개 |
| 관련 API·계약·UI 경로 테스트 | PASS — 26개, UI 경로 추가 확인 5개 |
| PostgreSQL 테스트 | PASS — 임시 저장 독립 판본 1개 + 사례 생성 파이프라인 2개 |
| Ruff / JS syntax / git diff whitespace | PASS |
| 전체 pytest | 1,764 passed, 9 failed, 46 deselected — 아래 기존 환경 오류 |
| Mypy, 변경한 Python 모듈 3개 | 기존 7개 오류 유지. 변경 전 라우터를 --shadow-file로 대입해 동일한 오류를 확인. 신규 타입 오류 없음 |
| 별도 보안 스캐너 | N/A — 새 의존성·외부 전송 경로 추가 없음. 출처 URL·입력 이스케이프·승인/저장 경계는 회귀 테스트로 확인 |

전체 pytest의 9개 실패는 기존과 동일한 PDF/OCR 테스트다. 이 Mac에 `/usr/share/fonts/google-noto-cjk/NotoSansCJK-Regular.ttc`가 없어 실패한다. 로그는 로컬 `data/interview-navigation-pytest.log`에 있다.

Mypy 기존 오류는 라우터의 인터뷰 입력 추론 5건, nullable ontology 1건, nullable asyncio task 1건이다. 이번 단계 탐색 작업에서 관련 없는 타입 코드를 수정하지 않았다.

## 브라우저 확인

- 실제 가상 사례에서 상단 단계 클릭, 이전·다음, 성공 기준/첫 대응의 기존 내용 복원 확인.
- 첫 대응 입력에 시험 문구를 추가하고 다른 단계 이동 → 새로고침 → 원래 단계 복원 확인. 시험 문구는 원문으로 되돌렸다.
- 미래 단계는 안내만 열고 생성·승인을 실행하지 않는 것 확인.
- 별도로 복제한 UI 검증용 과제에서 답안·배점을 수정하고 왕복 후 복원, 배점 99점일 때 다음 차단, 100점 저장 후 최종 확인 이동을 확인했다. 이 과제는 고정 테스트 자료이며 새 LLM 생성 결과가 아니다. 테스트용 DB 행은 정리했다.
- 기존 사례 `int-d283bb64151f4514a0df6842e76d5e25`는 revision 8, 검증 6개 통과, 담당자 확인 대기 상태다. 사례 JSON은 기존 산출물과 동일하며 확인/승인하지 않았다.
- 브라우저는 기존 사례의 6단계 확인 화면에 남겼다. 임시 뷰포트 설정은 원래대로 복원했다.
- 원본 작업 트리의 기록된 85개 파일 SHA-256 및 HEAD가 유지됨을 확인했다.

## Changed Files

- DESIGN.md — 인터랙션·저장·접근성·수용 기준
- src/task_spec/api/static/interviews.html — 공고 맥락, 저장 상태, 진행 탐색, 공통 이전/다음
- src/task_spec/api/static/interviews.css — 공용 토큰 기반 배치·입력·검토·반응형 구성
- src/task_spec/api/static/interviews.js — 화면 단계 분리, 단계별 폼, 자동 저장과 복원, 처리와 이동 분리
- src/task_spec/api/static/interview-flow.js — 탐색과 선행 조건 정책
- src/task_spec/api/routers/ui.py — 새 JS 파일 제공 허용
- src/task_spec/api/routers/interviews.py — 독립 임시 저장, 인터뷰 맥락 편집, 공고 옵션 조회
- src/task_spec/interview_store.py — 독립 초안 컬럼·판본·충돌 검사
- src/task_spec/interviews.py — 한국어 공고 절 이름의 띄어쓰기 허용
- tests/ui/interview_posting_search.test.cjs, tests/ui/interview_flow.test.cjs — 기존 UX 회귀 및 단계/저장 테스트
- tests/api/test_interview_drafts.py, tests/api/test_interview_drafts_pg.py — 임시 저장·맥락 편집·동시 저장
- tests/api/test_interview_contract.py, tests/api/test_ui.py — 공고 입력 계약·새 JS 경로

## Remaining Risks / Deferred

- 서로 다른 창에서 동시에 편집해 판본 충돌이 나면 자동으로 덮어쓰거나 병합하지 않는다. 오류와 미저장 내용을 화면에 유지하고 새로고침 후 확인을 안내한다.
- 실제 외부 LLM 호출은 이번 UI 작업에서 다시 실행하지 않았다. 기존 스트림·사례 생성 계약은 테스트로 확인했고 기존 사례의 검증 기록을 보존했다.
- 브라우저의 실제 OS 한글 입력기 키 이벤트를 직접 재현하지는 않았다. composition 이벤트 회귀 테스트와 입력 중 DOM을 교체하지 않는 구조로 확인했다.
- 어두운 테마는 공용 CSS 토큰을 상속하며 별도 다크 모드 시각 캡처는 하지 않았다.
- 운영 배포·승인·지원자 전달은 실행하지 않았다. 로컬 테스트 서버에서 확인 가능한 변경이다.

## Screenshots

- [데스크톱 단계 입력 화면](/Users/gimseonjae/Documents/Workspaces/p1-task-spec-integration/docs/demo/2026-11-17/interview-navigation/desktop-step.png)
- [담당자 검토 화면](/Users/gimseonjae/Documents/Workspaces/p1-task-spec-integration/docs/demo/2026-11-17/interview-navigation/desktop-review.png)
- [모바일 화면](/Users/gimseonjae/Documents/Workspaces/p1-task-spec-integration/docs/demo/2026-11-17/interview-navigation/mobile-step.png)
