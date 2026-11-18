# 평가 서비스 연동 API 계약

P1이 승인한 **명세 판본**을 평가 서비스가 서버 간 API로 조회한다. 모든 경로에는 `Authorization: Bearer <EVALUATION_SERVICE_TOKEN>`이 필요하다. 토큰이 없거나 틀리면 401, 승인되지 않은 판본이면 404다. URL의 `interview_id`와 `revision`을 함께 보관하면 같은 명세를 다시 받을 수 있다.

예시 파일: [고정 백엔드 사례의 분리 응답](examples/evaluation-handoff-preview.json). [전체 명세 초안](examples/smilegate_backend_evaluation_response_preview.json)에서 실제 LLM이 만든 공통 과제와 확장 슬롯을 사용하고, 결과 루브릭은 `result_rubric@1`로 실제 생성했다. **예시는 승인 전 초안**이다. 짚은 질문 답이 `null`이므로 지금 이 ID·판본으로 API를 호출해도 응답하지 않는다. 예시의 루브릭도 담당자가 사실과 배점을 확인해야 한다.

## 조회 순서와 공개 범위

| 호출 | 용도 | 공개 범위 |
|---|---|---|
| `GET /evaluation/specs` | 승인된 판본 목록 선택 | 평가 서비스 서버 전용 |
| `GET /evaluation/specs/{interview_id}/revisions/{revision}` | 공고·일반/짚은 질문·확인된 답·숨은 조건·함정·자료 역할·결과 루브릭을 포함한 전체 명세 | 평가 서비스 서버·채점기 전용 |
| `GET /evaluation/specs/{interview_id}/revisions/{revision}/candidate` | 지원자 문제 화면에 사용할 공개 필드 | 평가 서비스가 지원자에게 표시 가능 |
| `GET /evaluation/specs/{interview_id}/revisions/{revision}/materials/{artifact_id}` | 지원자가 요청한 자료 본문 | 평가 서비스가 요청 수를 검사한 뒤 해당 자료만 표시 |
| `GET /evaluation/specs/{interview_id}/revisions/{revision}/report` | 채용담당자 리포트의 문제·공고·결과 루브릭 | 채용담당자·채점기 전용 |

API 인증은 **평가 서비스의 호출 권한**을 확인한다. 지원자별 자료 요청 횟수(`max_requests`), 자료 공개 시점, 지원자 인증과 접근 기록은 평가 서비스가 관리한다. 이 API들을 브라우저에서 서비스 토큰으로 직접 호출하지 않는다.

`candidate`와 `materials`는 `?task_id=s1`처럼 승인된 확장 슬롯 ID를 선택할 수 있다. 생략하면 공통 과제를 반환한다. 존재하지 않는 과제 ID는 404다. 평가 서비스는 지원자에게 배정한 과제 ID만 사용한다.

### 지원자 문제 응답 (`candidate_response`)

| 필드 | 의미 | 예시 값 |
|---|---|---|
| `interview_id`, `revision`, `task_id` | 승인 판본과 과제 식별자 | `int-8b33…`, `5`, `…-common-3` |
| `task_mode` | 현재 과제 유형 | `diagnostic` |
| `title`, `scenario` | 지원자에게 보여줄 제목·상황 | `길드전 점수 집계 서비스 커넥션 획득 타임아웃 진단` |
| `deliverables` | 제출할 결과물 목록 | `원인 분석 보고서: 증상 → 자료 근거 → 원인 구조…` |
| `time_limit_min`, `constraints` | 제한 시간과 공개 제약 | `60`, `["no_pii"]` |
| `max_requests` | 평가 서비스가 관리할 자료 요청 상한 | `3` |
| `materials[].artifact_id`, `materials[].title` | 처음 표시할 자료 목록. 본문과 정답 역할은 없음 | `a1`, `배포 환경 설정 파일` |
| `code_package_ref` | 별도 담당자가 코드 패키지를 연결할 때 쓸 선택 참조 | `null` — 첫 진단 과제에는 실행 코드 없음 |

이 응답에는 자료 `content`, 자료 `role`, `hidden_requirements`, `traps`, 질문 답, 평가 루브릭이 없다. 확장 슬롯 후보를 지원자에게 자동으로 표시하지 않는다. 평가 서비스가 배정한 슬롯 ID로 별도 조회한다.

### 자료 본문 응답 (`material_response`)

| 필드 | 의미 | 예시 값 |
|---|---|---|
| `interview_id`, `revision`, `task_id` | 자료가 속한 판본·과제 | `int-8b33…`, `5`, `…-common-3` |
| `artifact_id`, `title` | 요청한 자료 ID와 제목 | `a1`, `배포 환경 설정 파일` |
| `content` | 그 자료의 본문만 | `# application-prod.yml`로 시작하는 설정 내용 |

존재하지 않는 자료 ID는 404다. 자료 역할(`key`, `support`, `distractor`)은 본문 응답에도 넣지 않는다. 역할은 전체 비공개 명세에서만 조회한다.

### 리포트 응답 (`report_response`)

| 필드 | 의미 | 예시 값 |
|---|---|---|
| `interview_id`, `revision`, `posting_id` | 출처 판본·공고 ID | `int-8b33…`, `5`, `smilegate_2026#004` |
| `job_posting.company`, `.title`, `.text` | 확정 공고의 회사·직무·문안 | `스마일게이트`, `게임 플랫폼 백엔드 개발자` |
| `problem.task_id`, `.title`, `.scenario`, `.deliverables` | 공통 과제 정보 | `…-common-3`, `길드전 점수 집계…` |
| `problem.extension_slots[]` | 추가 과제 후보의 ID·제목 | `s1`, `s2`, `s3` |
| `result_rubrics[]` | 공통 과제와 각 확장 슬롯의 결과 기준 | 공통 과제 1개 + 슬롯 3개 |

`result_rubrics[]`는 과제마다 하나씩 있으며, 각 과제의 `criteria[].max_points` 합계는 100이다.

| 결과 기준 필드 | 의미 | 고정 사례 공통 과제 `r1` 예시 |
|---|---|---|
| `task_id` | 기준이 적용되는 과제 | `…-common-3` |
| `criteria[].criterion_id` | 과제 내부 항목 ID | `r1` |
| `criteria[].expected_result` | 기대하는 결과·원인·설계 | 같은 트랜잭션의 중첩 커넥션 요청에 따른 대기 순환 진단 |
| `criteria[].evidence` | 판단할 자료 ID와 확인할 사실 | `a4`의 풀 스냅샷, `a10`의 트랜잭션 코드 |
| `criteria[].partial_credit` | 일부 점수를 줄 조건 | 원인을 언급하지만 자료와 인과관계가 부족한 경우 |
| `criteria[].full_credit` | 만점을 줄 조건 | 증거와 원인 구조를 연결해 설명한 경우 |
| `criteria[].max_points` | 해당 항목의 최대 점수 | `40` |

이 기준은 **결과물**을 평가하기 위한 것이다. 자료 요청 순서, AI 대화와 제안 선택 과정에 대한 루브릭, 실제 점수·AI 평가 근거·사람의 수정 점수와 수정 근거는 평가 서비스가 저장한다. P1은 해당 채점 결과를 생성하거나 보관하지 않는다.

## 비공개 전체 명세에서 평가 서비스가 사용할 데이터

| 필드 | 사용처 | 고정 사례 예시 |
|---|---|---|
| `general_questions[]` | AI 도우미가 일반 질문에 관련 자료 ID를 안내하고 직접 정답을 말하지 않는 규칙 | `원인을 어떻게 찾나요?` → `a4`, `a1`, `a2` |
| `targeted_questions[]` | 지원자가 숨은 조건을 직접 짚었을 때 확인된 답을 적용 | `q1`, 답은 예시에서 아직 `null` |
| `common_task.artifacts[].role` | 자료의 핵심·보조·주의 역할 구분 | `support` 등 |
| `common_task.traps[]`, `hidden_requirements[]` | 함정 판단과 비공개 채점 근거 | 근거 없는 풀 크기 증설, 풀 대기 순환 |
| `evaluation_intent`, `evaluation_criteria` | 역량 평가 의도와 기존 1·3·5 행동 참고 기준. 과정 점수 계약은 아님 | 자료 요청과 AI 답 검증에 관한 기준 |
| `result_rubrics[]` | 결과 채점 기준 | `r1` 40점 등 |

기본 코드·폴더 경로·테스트 코드·컨테이너 이미지는 별도 담당자가 제공한다. 첫 고정 진단 사례에는 코드 패키지가 없으며 P1은 테스트 코드 API를 제공하지 않는다. 이후 코딩 과제 패키지는 `task_id`와 승인 `revision`으로 대응시킨다.

## 실패와 호환성

- `401`: 서비스 토큰 누락 또는 오류.
- `404`: 승인되지 않은 판본 또는 없는 자료 ID.
- `409`: 과거에 승인되어 `result_rubrics`가 없는 판본의 리포트 조회. 전체 명세 조회는 계속 가능하다.
- 기존 전체 명세 API는 유지한다. 새로운 승인 판본에만 `result_rubrics`가 필수이며, 채용담당자가 루브릭을 확인해야 승인할 수 있다.
