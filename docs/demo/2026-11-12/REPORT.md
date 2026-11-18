# 채용담당자 인터뷰 → 과제 생성 → 평가팀 인계 데모

**실행일:** 2026년 11월 12일 (KST)  
**최종 상태:** 승인 완료, 평가팀 조회 가능  
**인터뷰 ID:** `int-0a8241c243984ba585eef304f4059c1a`  
**평가팀이 사용할 승인 판본:** **18**

이 리포트는 가상의 채용담당자 입력으로 인터뷰를 시작해 실제 LLM을 호출하고, 생성 결과를 검토·수정·승인한 뒤 평가팀 API에서 다시 조회한 기록이다. 화면 사진은 실행 중인 로컬 서비스에서 Playwright로 촬영했다. [요청별 실행 기록](artifacts/execution-log.json), [최종 전체 명세](artifacts/approved-full-response.json), [지원자용 응답](artifacts/candidate-response.json), [리포트용 응답](artifacts/report-response.json)을 함께 전달할 수 있다.

## 1. 데모 입력

| 항목 | 입력 |
|---|---|
| 회사·직무 | 가상의 `루멘게임즈(데모)` · 게임 플랫폼 백엔드 엔지니어 |
| 채용 목적 | 길드전 점수 집계 서비스의 시즌 전환과 이벤트 피크에 대응할 백엔드 엔지니어 채용 |
| 담당 업무 | Java/Spring Boot REST API, Kafka 이벤트 처리, MySQL 저장·트랜잭션, 장애 분석 |
| 필수 조건 | Java·Spring Boot API 개발, MySQL 커넥션 풀·트랜잭션 이해, 로그·메트릭 진단 경험 |
| 우대 조건 | Kafka 이벤트 처리·운영 경험 |
| 프로젝트 태그 | `[개요]` 길드전 점수 집계, `[기능 명세]` Kafka 소비·점수 갱신·조회·감사 기록, `[데이터 모델]` `guild_event`, `guild_score`, `audit_event` |
| `[알려진 문제]` | 입력하지 않음. 따라서 고정 공개 백엔드 사례로 돌아간 사실을 승인 화면에 표시 |
| 선택 역량 | `comp:sw.rest_api`, `comp:sw.spring`, `comp:infra.incident` |

![인터뷰 시작 화면](screenshots/01-start.png)

채용담당자 답변 3개를 순서대로 보낸 뒤 LLM이 공고 초안을 작성했다. 공고에는 팀 소개·담당업무·자격요건·우대사항이 들어갔고, 담당자가 문안을 확인한 후 직군 추천과 공고 등록으로 진행했다. [실제 공고 초안](artifacts/jd-draft.json)과 [직군 추천 결과](artifacts/posting-suggestion.json)를 보존했다.

![실제 LLM이 작성한 공고 검토 화면](screenshots/02-jd-review.png)

![공고 확인과 직군 추천 화면](screenshots/03-posting-review.png)

프로젝트 네 태그 중 세 개를 입력해 파싱·검사를 거쳤다. 온톨로지 후보를 확인하고 직무와 과제에 맞는 역량 세 개를 채용담당자 역할로 선택했다. 온톨로지 판본은 `v2026-11-06f@60d5031+dirty`였다. [프로젝트 확인본](artifacts/project-confirmed.json)과 [역량 후보](artifacts/competencies.json)가 남아 있다.

![온톨로지 역량 선택 화면](screenshots/04-competencies.png)

## 2. 실제 생성 호출과 검토

로컬 API를 통해 다음 모델 호출이 실제로 수행됐다. 수치는 해당 HTTP 요청의 경과 시간으로, 모델 호출만의 순수 지연은 아니다.

| 단계 | 모델·프롬프트 | 결과 | 요청 경과 |
|---|---|---|---:|
| 공고 초안 | `recruiter_jd@1`, `opencode:qwen3.8-flash` | JD 검사 통과 | 12.25초 |
| 직군 추천 | `suggest_field@2`, `openai:gpt-4.1-mini` | `sw.backend`, `ind.game` 추천 | 3.26초 |
| 공통 과제·확장 슬롯·결과 루브릭 | `draft_task@3`, `draft_slot@1`, `result_rubric@1`; OpenCode Qwen | 공통 1개, 확장 3개, 루브릭 4개 초안 | 486.66초 |
| 공통 과제 수정 후 루브릭 재생성 | `result_rubric@1` | 변경된 과제에 맞춰 재생성 | 103.92초 |
| 확장 슬롯 하나 제외 후 루브릭 재생성 | `result_rubric@1` | 공통·확장 2개에 대한 루브릭 | 73.94초 |

첫 과제 생성 요청에서는 `draft_task@3`가 자동 검증에 따라 한 번 재요청됐다. 재요청 후에도 공개 원 사례의 수치와 오류 문구가 일부 남아 **검토 플래그**가 표시됐다. 담당자 역할로 자료 `a1`, `a2`, `a4`의 식별 문구와 수치를 바꾸고, 원인 구조는 유지했다. [최초 생성 초안](artifacts/generated-draft.json), [수정 기록](artifacts/manual-correction.json), [검토된 초안](artifacts/reviewed-draft.json)에서 전후를 확인할 수 있다.

![원 사례 표현 검토 플래그가 있는 최초 과제 화면](screenshots/05-task-review-before-fix.png)

수정 API가 처음에는 오래된 자동 검증 경고를 최상위 `review_flags`에 남겼다. 이 데모 중 공통 과제를 다시 생성할 때 플래그를 재계산하도록 코드를 수정하고 회귀 테스트를 추가했다. 최종 판본의 검토 플래그에는 공개 사례 사용 안내만 남는다.

![자료 수정 후 과제 검토 화면](screenshots/06-task-review-after-fix.png)

또한 첫 초안의 확장 슬롯 `s3`에서 `this.recalculateTier()`의 Spring 프록시 우회와 해당 메서드의 `TransactionInterceptor` 로그가 동시에 서술된 모순을 발견했다. 이미 승인해 둔 판본 14를 수정하지 않고, 새 판본에서 `s3`를 제외했다. [검토 발견 기록](artifacts/review-finding.json)에 이유를 적었다. `s1` 루브릭 `r2`도 Lua 스크립트를 분리해 원자성을 잃는 해법을 만점으로 인정하지 않도록 사람이 수정했다. [루브릭 수정 전후](artifacts/rubric-manual-edit.json)를 확인할 수 있다.

## 3. 최종 과제와 질문·루브릭

최종 공통 과제 제목은 **「매치 결과 저장 API 간헐적 타임아웃」**이다. 과제 안의 가상 서비스 `블루스톰 게임즈`는 공고의 가상 회사와 별도의 사례 배경이다. 지원자는 60분 동안 피크 시간대의 간헐적 503 응답을 조사하고, 자료 10개 중 최대 3개를 요청해 근거를 제시한다. 제출물은 자료 선택 이유, 원인 분석, 즉시·구조적 복구, API 오류 응답 개선이다. 공통 과제와 확장 슬롯 `s1`(Redis Cluster 랭킹 갱신), `s2`(매치 리플레이 이벤트 누락)가 최종 명세에 들어갔다.

![최종 질문 답변·루브릭 확인 화면](screenshots/08-confirmed-review.png)

| 구분 | 최종 내용 |
|---|---|
| 일반 질문 1 | “원인을 어떻게 찾나요?” → 자료 `a1`, `a3`, `a4`를 요청해 판단하도록 안내. 원인·정답은 직접 제공하지 않음 |
| 일반 질문 2 | “어떤 자료를 먼저 봐야 하나요?” → 자료 `a2`, `a5`, `a6`을 요청해 판단하도록 안내 |
| 짚은 질문 | 트랜잭션 중 추가 커넥션 요청을 직접 물으면, 감사 기록의 `REQUIRES_NEW`와 동일 `DataSource` 사용 사실까지만 제공. 교착 여부·해법은 확정하지 않고 `a2`, `a9`를 요청해 판단하도록 안내 |
| 자료 요청 규칙 | 지원자용 응답에는 자료 제목만 제공. 자료 본문은 평가 서비스가 별도 API로 가져오고 3회 제한을 관리 |

짚은 질문의 답과 결과 루브릭은 채용담당자 역할로 **명시적으로 확인**한 후 승인했다. 초기에 답 미확정·루브릭 미확정 상태로 승인을 시도했을 때 각각 `422`로 막힌 것도 확인했다. [확인된 답](artifacts/targeted-answer.json)과 [확인된 루브릭](artifacts/rubric-confirmed.json)을 보존했다.

| 과제 | 결과 평가 항목 | 배점 |
|---|---|---:|
| 공통 | `r1` 추가 커넥션 획득과 풀 대기 순환을 근거로 원인 설명 | 40 |
| 공통 | `r2` 즉시 대응과 구조적 복구를 구분 | 35 |
| 공통 | `r3` 503 응답 본문·`Retry-After`·재시도 안내 설계 | 25 |
| `s1` | `r1` Redis Cluster `CROSSSLOT`과 예외 삼킴 식별 | 55 |
| `s1` | `r2` 같은 슬롯에 키를 배치하고 Lua 원자성 유지 | 45 |
| `s2` | `r1` DTO 매퍼의 이벤트 타입 화이트리스트 누락 식별 | 50 |
| `s2` | `r2` 새 타입에 대응하는 재발 방지 설계 | 50 |

각 항목에는 결과 기대값, 판단 근거, 부분 점수 기준, 만점 기준, 최대 점수가 들어 있다. 과제별 합계는 각각 100점이다. 전체 세부 문구는 [최종 평가팀 명세](artifacts/approved-full-response.json)의 `result_rubrics`를 기준으로 한다.

## 4. 승인과 평가팀 API 조회

최종 **판본 18**은 2026년 11월 12일 **16:35:31 KST**에 승인됐다. 인터뷰 자체의 현재 작업 판본은 19이며, 평가팀은 승인된 판본 번호 18로 조회해야 한다. 승인 기록은 [approval.json](artifacts/approval.json)에 있다.

![최종 승인 화면: 평가팀 경로에 판본 18 표시](screenshots/09-approved.png)

| 조회 | 결과 | 전달 범위 |
|---|---:|---|
| `GET /evaluation/specs` | `200` | 승인 목록에 18과 이전 14가 함께 표시됨. **18을 선택** |
| `GET /evaluation/specs/{id}/revisions/18` | `200` | 공고, 프로젝트, 전체 과제·자료, 숨은 요구, 질문 답, 평가 기준·루브릭 |
| `GET /evaluation/specs/{id}/revisions/18/candidate` | `200` | 제목·상황·제출물·자료 제목만. 숨은 요구·정답·루브릭 없음 |
| `GET /evaluation/specs/{id}/revisions/18/materials/a1` | `200` | 요청된 자료 `a1` 본문 |
| `GET /evaluation/specs/{id}/revisions/18/report` | `200` | 공고·문제 정보·결과 루브릭 |
| `GET /evaluation/specs/{id}/revisions/18/candidate?task_id=s1` | `200` | 선택한 확장 슬롯의 지원자용 문제 |
| 인증 헤더 없는 전체 명세 요청 | `401` | 접근 거부 |
| 승인되지 않은 판본 19 요청 | `404` | 조회 거부 |

![최종 판본 18의 지원자용 API: 자료 제목만 표시](screenshots/10-candidate-api.png)

![요청한 자료 a1 조회 화면](screenshots/12-material-api.png)

![최종 판본 18의 리포트용 API: 결과 루브릭 포함](screenshots/11-report-api.png)

판본 14는 첫 승인 이력으로 남아 있지만 앞서 발견한 `s3` 모순이 있다. 평가팀에 전달할 판본은 **18**로 고정해야 한다. `code_package_ref`는 이번 진단 과제에서 `null`이며, 시작 코드·컨테이너 이미지는 별도 담당 범위다.

## 5. 확인 결과와 범위

[자동 검증 기록](artifacts/verification.json)의 19개 항목이 모두 통과했다. 최종 승인 판본, 공개 사례 선택, 질문 답 확인, `s3` 제거, 과제별 100점, 원 사례 문구 제거, 오래된 플래그 제거, `s1` 원자성 유지, 지원자 응답의 비공개 필드 제외, 자료·리포트 응답 일치, 인증·미승인 판본 거부 등을 검사했다. API 비 LLM 테스트도 `uv run pytest -q tests/api -m 'not llm'`로 **31개 통과**했다.

이 데모의 채용담당자와 승인자는 시뮬레이션한 역할이다. 실제 LLM 생성은 수행했지만 실제 지원자 풀이·채점·과정 평가는 수행하지 않았다. LLM 출력은 자동 검사만으로 충분하지 않아, 공개 사례 표현·기술적 일관성·루브릭의 만점 조건을 사람이 검토했다. 승인된 과거 판본 14는 불변 이력으로 남으므로 연동 시 판본 18을 지정해야 한다.
