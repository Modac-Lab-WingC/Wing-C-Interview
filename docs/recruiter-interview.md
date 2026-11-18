# 채용담당자 인터뷰와 평가팀 인계

어드민 화면은 `/ui/interviews.html`입니다. 기존 `/ui/`에서 링크로 이동할 수 있습니다. 운영 환경에서는 기존 어드민 UI와 같이 프록시 인증 뒤에 둡니다.

과제 작업대에서 **등록된 공고 찾기**로 공고를 선택하면 `POST /interviews`에 `posting_id`를 보내 출제 대화를 시작합니다. 선택한 공고의 직무와 역량을 사용하고, 공고 문장에 명시된 기대 성과와 판단 기준은 체크리스트에 미리 채웁니다. 남은 팀 맥락 질문에 답하면 사례 선택으로 이어집니다. 실제 사례를 선택하면 공고 문장과 팀 답변을 함께 참고해 부족한 사실부터 묻습니다.

## 진행 순서

1. `POST /interviews`로 회사·직무명을 입력합니다. 응답의 `interview_id`와 `revision`을 보관합니다.
2. `POST /interviews/{id}/messages`에 답변을 한 번씩 보냅니다. 채용 목적, 업무 범위, 필수·우대 조건을 확인한 뒤 90일 내 기대 성과와 실제로 판단이 갈렸던 상황의 선택지·제약·결정 기준을 묻습니다. 다섯 번째 답변 뒤 공고 초안이 나옵니다. 마지막 두 질문에는 `미정`으로 답할 수 있습니다.
3. 담당자가 문안을 확인한 뒤 `POST /interviews/{id}/jd`로 보냅니다. 내부적으로 기존 공고 추천 API를 사용합니다.
4. 추천된 직군·업종을 확인해 `POST /interviews/{id}/posting`으로 공고를 등록합니다. 추천 목록이 비면 `GET /interviews/{id}/posting-options`에서 전체 선택지를 확인할 수 있습니다.
5. `POST /interviews/{id}/project`에 프로젝트·실제 장애 사례를 적습니다. 자유 서술과 `[개요]`, `[기능 명세]`, `[데이터 모델]`, `[알려진 문제]` 태그를 모두 받으며 불완전한 입력도 추가 질문으로 보완합니다. `조치:`와 기존 `해결:` 표기를 모두 쓸 수 있습니다. 빈 값은 사례 인터뷰를 시작하며 공개 사례를 자동 선택하지 않습니다.
6. `incident_interview` 단계에서 `POST /interviews/{id}/messages`로 답합니다. 이미 제공한 프로젝트·공고 정보와 대화를 읽어 부족한 사실을 한 질문씩 확인합니다. 증상, 확인된 원인과 근거, 실제 조치와 결과, 흔한 대응과 실패 이유, 발생 조건이 필요합니다. 정확한 규모는 정성적 조건으로 대신할 수 있습니다. 모르는 사실을 임의로 완성하지 않습니다. 비밀 값·연락처는 거부하고 이름 표기와 회사명은 토큰으로 바꾼 뒤 저장·모델 호출합니다.
7. 정보가 모이면 `incident_review` 단계에 새 `PublicIncident` JSON(`incident_draft`)과 근거 인용을 표시합니다. 공개 사례의 내용이나 출처를 복사하지 않습니다. 담당자는 내용을 수정하고 JSON을 내려받을 수 있습니다. 실제 사례를 확보하지 못하면 `POST /interviews/{id}/incident/source`에 `{source: "public_fixed", revision: …}`를 보내 해당 직군의 공개 사례를 **별도로 선택**해 검토합니다. `source: "known_problem"`은 인터뷰 사례 작성으로 돌아갑니다.
8. `POST /interviews/{id}/incident/confirm`에 `{incident: <최종 PublicIncident>, reviewer: <확인자>, revision: …}`를 보냅니다. ID·직군·출처는 바꿀 수 없고, 공개 사례를 편집하려면 인터뷰 사례로 다시 작성해야 합니다. 확인 후 `competencies` 단계가 됩니다. `verified`는 공개 원문 검증 의미를 유지하므로 인터뷰 사례는 확인 후에도 `false`입니다. 사람의 확인자·시각·판본·JSON 지문은 `incident_confirmation`에 별도로 남습니다.
9. `GET /interviews/{id}/competencies`에서 근거가 있는 역량을 보고 `POST /interviews/{id}/competencies`로 2~3개를 확인한 뒤 `POST /interviews/{id}/generate`를 호출합니다. 확인본만 생성기에 전달하며, 사례 확인 없이 생성할 수 없습니다. 인터뷰 사례는 공개 사례 파일 없이도 사용할 수 있습니다.
10. 팀 맥락을 입력했다면 공통 과제의 상황·제출물·행동 기준과 결과 루브릭에 그 맥락이 반영됐는지 검토합니다. 일반 질문은 자료 ID만 안내합니다. 짚은 질문 답은 `POST /interviews/{id}/answers`로 모두 확인하고, 과제별 결과 루브릭은 `POST /interviews/{id}/rubrics`로 확인합니다. 각 과제의 배점 합계는 100점이어야 합니다. 두 확인을 마친 뒤 `POST /interviews/{id}/approve`가 승인 판본을 만듭니다.
11. `POST /interviews/{id}/revise`는 `target=jd|project|incident|common|questions|rubrics|all`을 받습니다. 프로젝트·사례 변경은 사례 확인과 후속 과제를 무효화합니다. 질문 변경은 답을 지우고 결과 기준 변경은 루브릭을 다시 확인합니다. 이미 승인된 판본은 보존합니다. 모든 변경에는 현재 `revision`이 필요하며 오래된 판본은 409입니다. 모델 호출이 실패하면 503을 반환하고 마지막 정상 저장 상태에서 재시도합니다.

팀 답변은 검토 화면과 평가팀용 전체 명세의 `team_context`에서 확인합니다. 지원자용 응답에는 과제에서 공개하기로 한 상황과 제출물이 담깁니다. 사례 초안·확인본·근거·모델 provenance는 기존 인터뷰 JSONB 안에 저장하며 DB 스키마 변경은 없습니다. 사례 확인 정보가 없는 기존 미승인 작업본은 사례 인터뷰로 돌아가고, 기존 승인 판본의 평가팀 조회는 유지합니다. 사례는 인터뷰당 한 건이며 최신 main의 기능형 확장 스키마는 포함하지 않습니다.

## 평가팀 API

`.env`에 `EVALUATION_SERVICE_TOKEN`을 설정합니다. 비어 있으면 평가팀 API가 닫힙니다. 평가팀은 `Authorization: Bearer <token>`으로 다음 API를 호출합니다.

- `GET /evaluation/specs`: 승인된 명세 판본 목록
- `GET /evaluation/specs/{interview_id}/revisions/{revision}`: 판본 고정 전체 명세
- `GET /evaluation/specs/{interview_id}/revisions/{revision}/candidate`: 지원자 문제 화면에 표시할 필드만
- `GET /evaluation/specs/{interview_id}/revisions/{revision}/materials/{artifact_id}`: 요청한 자료 본문
- `GET /evaluation/specs/{interview_id}/revisions/{revision}/report`: 문제·공고·결과 평가 루브릭

상세 응답에는 공고 문안, 프로젝트 네 태그, 확인한 사례 JSON·확인 정보·provenance, 온톨로지 판본·선택 역량, 공통 과제·확장 슬롯, 자료 본문·역할, 숨은 조건, 일반·짚은 질문과 확인된 답, 평가 의도·행동 기준·결과 루브릭이 포함됩니다. `image_ref`는 이미지 제작 결과를 연결할 선택 필드이며 현재 `null`입니다. 지원자 원본 문서와 가명화 매핑은 이 저장소에 넣지 않습니다. 용도별 응답의 필드와 공개 범위는 [평가 서비스 API 계약](evaluation-team-api.md)을 참고하세요.

## 로컬 확인

테스트 DB에는 `v2026-11-06f@60d5031+dirty` 온톨로지 레플리카를 적재합니다. 아래 명령은 새 흐름의 입력 경계, 채팅→공고 등록, 실제 온톨로지·고정 사례→승인, 판본 고정·인증을 검증합니다.

```bash
uv run pytest -q tests/api/test_interview_contract.py tests/api/test_interview_incident.py tests/api/test_interview_jd_pg.py tests/api/test_interview_generation_pg.py tests/api/test_interview_handoff_pg.py -m 'not llm'
```
