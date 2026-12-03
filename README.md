# Wing-C-Interview — 채용 인터뷰·과제 명세

> 레포 `Modac-Lab-WingC/Wing-C-Interview`. 과제 명세 서비스(Wing-C-Assignment)를 바탕으로 **채용담당자 인터뷰**를 더한 레포입니다.
> 파이썬 패키지 이름은 그대로 `task-spec`(`src/task_spec`)입니다.

채용담당자와 대화해 팀의 **실제 장애 사례·처음 시도한 대응·성공 기준·기준 답안**을 정리하고, 이를 바탕으로 공고의 **공통 과제 명세**를 만들어
사람이 승인한 판본을 평가 서비스에 넘깁니다. 지원자 이력서로 경험 검증 문항을 만드는 명세 파이프라인도 함께 들어 있습니다.

- 이 레포는 **과제 명세까지**만 다룹니다. 시작 코드·숨은 테스트·컨테이너 이미지 빌드, 전달, 채점은 들어 있지 않습니다.
- 고영향 AI(AI 기본법)로 다루므로 최종 판단은 사람이 합니다. 명세는 사람이 승인해야만 확정되고, 승인 없이 확정되는 경로는 없습니다.
- 명세 스키마의 기준은 [`docs/design/task-spec-schema.md`](docs/design/task-spec-schema.md), 규칙·불변식 전체는 [`CLAUDE.md`](CLAUDE.md) 입니다.

## 전체 흐름

```
채용담당자 인터뷰 (POST /interviews)
  공고 → 프로젝트·사례 대화 → 처음 시도한 대응 → 성공 기준·기준 답안 → 사례 확인
  → 역량 선택 → 공통 과제 명세 생성 → 짚은 질문 답 → 명세 판본 승인
                                                            │
                                                            ▼
                                   평가 서비스가 승인 판본 조회 (GET /evaluation/specs/…)

공고 + 이력서 → 명세 그래프 (POST /runs) → 명세 승인 (interrupt) → 확정 명세 (GET /runs/{id}/spec)
```

## 채용담당자 인터뷰

어드민 화면은 `/ui/interviews.html` 입니다. 진행 순서와 각 API 의 자세한 규칙은 [`docs/recruiter-interview.md`](docs/recruiter-interview.md) 에 있습니다.

| 단계 | 하는 일 |
|---|---|
| 공고 | 기존 공고에서 시작하거나, 담당자 답변으로 공고 초안을 만들어 등록합니다 |
| 사례 대화 | 프로젝트·실제 장애 사례를 받아, 부족한 사실(증상·원인과 근거·조치와 결과·흔한 대응과 실패 이유·발생 조건)을 한 질문씩 확인합니다 |
| 처음 시도한 대응·성공 기준 | 실패한 첫 시도와 성공 기준을 받아 기준 답안을 만들고, 별도 검토자 프롬프트로 검증합니다 |
| 사례 확인 | 담당자가 검토 문서를 확인합니다. 실제 사례가 없으면 그 직군의 공개 사례를 따로 고를 수 있습니다 |
| 역량·명세 생성 | 근거가 있는 공고 역량 2~3개를 고르고 공통 과제 명세를 만듭니다 (기능형은 직군 템플릿의 manifest 를 참고) |
| 짚은 질문·승인 | 숨은 조건마다 지원자가 물으면 알려 줄 답을 정한 뒤 명세 판본을 승인합니다. 승인한 판본은 바뀌지 않습니다 |

- 담당자 글의 비밀 값·연락처는 거부하고, 이름 표기와 회사명은 토큰으로 바꾼 뒤 저장·모델 호출합니다.
- 모든 변경에는 현재 `revision` 이 필요하고, 오래된 판본으로 보낸 요청은 409 입니다.

### 평가 서비스 인계

`.env` 에 `EVALUATION_SERVICE_TOKEN` 을 설정하면 평가 서비스가 `Authorization: Bearer <token>` 으로 승인된 명세 판본을 조회합니다. 비워 두면 API 가 닫힙니다.
계약은 [`docs/evaluation-team-api.md`](docs/evaluation-team-api.md) 에 있습니다.

## 명세 파이프라인 (지원자 이력서)

```
START → posting_profile ─┬─ (문서 있음) ingest → pseudonymize ─┬─ (통과) extract_claims → assign_roles
                         │                                      └─ (누락 검사 실패) END
                         └─ (문서 없음) evidence
assign_roles → [retrieve_t1 ∥ retrieve_t2] → evidence → verify_overlap → compare → draft_spec → approval
approval ─ approved → finalize → END  /  revise → draft_spec  /  rejected → END
```

| 단계 | 노드 | 하는 일 | LLM |
|---|---|---|---|
| ① | `posting_profile` | 공고 → 직군·업종·요구 역량 (온톨로지 조회) | 없음 |
| ② | `ingest` | PDF(텍스트층·스캔 OCR)·DOCX·HWPX·TXT 추출, 레이아웃 복원, ⟦칸⟧ 구조화 | 없음 |
| ② | `pseudonymize` | 이름·연락처·학교·회사 등 치환 + 누락 검사. 실패하면 여기서 멈춤 | 없음 (로컬) |
| ② | `extract_claims` | 검증할 주장 추출 (이력서에서만) | 있음 |
| ② | `assign_roles` | 칸 위치로 역할(참여/주도/설계) 규칙 판정 | 없음 |
| ③ | `retrieve_t1` | 주장 → 역량 후보 (패턴 + BM25 RRF, 공고 역량 가산점 → LLM 선택) | 있음 |
| ③ | `retrieve_t2` | 이력서↔자기소개서 연결 — 자기소개서를 쓰지 않아 현재 보류 | — |
| ③ | `evidence` | 역량 → NCS 수행준거·KSA / ESCO 그래프 조인 | 없음 |
| ④ | `verify_overlap` | 공고 역량마다 지원자 주장으로 확인되는지 판정 (근거 주장 필수) | 있음 |
| ④ | `compare` | 선택 경로 + 확인 경로를 규칙으로 합쳐 공고 역량과 대조, 검증 후보 주장 순위 | 없음 |
| ④ | `draft_spec` | 공통 과제(공고 기준 — 이슈형·기능형)·확장 슬롯 + 경험 검증 문항 초안 | 있음 |
| ④ | `approval` | LangGraph `interrupt()` — 승인 / 수정 요청 / 반려 | — |
| ④ | `finalize` | 승인된 명세 확정, 공통 과제 저장 | 없음 |

자세한 그래프·State 설계는 [`.claude/skills/pipeline-graph/SKILL.md`](.claude/skills/pipeline-graph/SKILL.md).

## 공통 과제 유형

공통 과제는 공고 단위로 한 번 만들고, 같은 공고 지원자는 모두 같은 과제를 받습니다.

| | 이슈형 (`incident`) | 기능 개발형 (`feature`) |
|---|---|---|
| 지원자가 하는 일 | 겉 증상을 보고 자료를 골라 요청하며 원인 진단·대응 | 1단계 구현 → 2단계 디버깅 (배포 뒤 운영 증상 진단·수정) |
| 숨긴 것 | 원인 구조, 흔한 처방이 틀리는 함정 | 숨은 요구 — 흔한 구현이 놓치는 조건 |
| 명세에 담는 것 | 상황 글·자료·관찰 항목·행동 기준 | 공개 요구·공개 수용 기준·숨은 요구·허용 설계·2단계 증상 |
| 생성 프롬프트 | `draft_task` | `draft_feature_task` |

- 유형은 공고 주 역량으로 고릅니다 — 진단 역량이 만드는 역량보다 많을 때만 이슈형. 규칙 데이터는 `src/task_spec/resources/task_kind/<직군>.json`.
- 기능형 기본값은 `FEATURE_TASK_DEFAULT`(기본 `false`)로 켭니다. 꺼져 있으면 규칙이 기능형이어도 이슈형으로 만들고 명세에 표시합니다.
- 승인자는 수정 요청(`revise_target=common`)에 `task_kind` 를 넣어 유형을 바꿀 수 있습니다.
- 기능형 명세는 직군 템플릿(`templates/<직군>/<스택>/vN/manifest.yaml` + `CURRENT`)의 실패 사유·조절값 이름을 참고합니다. 템플릿의 코드·하네스는 이 레포에 없습니다.

## 빠른 시작 (로컬 개발)

### 요구 사항

- Python 3.11+, [uv](https://docs.astral.sh/uv/)
- podman (또는 docker) — PostgreSQL 16 + pgvector 컨테이너
- tesseract-ocr (`kor`, `eng`) — 스캔 PDF 를 다룰 때만
- 온톨로지 산출물 (`ontology.sqlite`, `schema_pg.sql`) — 온톨로지 레포의 버전 고정 릴리스
- OpenAI · OpenCode API 키

### 1. 의존성 설치

```bash
uv sync
```

### 2. DB 기동

```bash
TASK_DB_PASSWORD=<pw> docker/db/run.sh     # task_db 컨테이너, 127.0.0.1:5434
```

`task_db`(운영·로컬)와 `task_db_test`(통합 테스트) 두 DB 가 만들어집니다. 자세한 내용은 [`docker/db/README.md`](docker/db/README.md).

### 3. 환경 변수

```bash
cp .env.example .env
# OPENAI_API_KEY, OPENCODE_API_KEY, OPENCODE_BASE_URL, DATABASE_URL, TEST_DATABASE_URL 채우기
# 평가 서비스 인계를 쓰려면 EVALUATION_SERVICE_TOKEN 도
```

`.env` 는 앱이 pydantic-settings 로 직접 읽습니다. 전체 항목과 설명은 [`.env.example`](.env.example) 에 있습니다.

### 4. 온톨로지 적재

온톨로지 레포 산출물을 `data/ontology/` 아래에 두고 PostgreSQL 에 버전별 스키마로 적재합니다.

```bash
uv run python -m task_spec.ontology.load_pg \
  --sqlite data/ontology/src/data/build/ontology.sqlite \
  --schema-sql data/ontology/src/scripts/db/schema_pg.sql \
  --rules-root data/ontology/src
# --rules-root: 새 공고 매칭 규칙도 같은 버전으로 적재 (POST /postings 에 필요)
# 통합 테스트 DB 에도 적재하려면 --target test
```

적재한 버전은 `public.ontology_registry` 에 기록됩니다. `.env` 의 `ONTOLOGY_VERSION` 이 적재된 버전과 맞지 않으면 앱이 뜨지 않습니다 (`dev` = 가장 최근 적재 버전, 개발용).

### 5. 서버 실행

```bash
uv run uvicorn task_spec.api.app:app --port 8000
curl -s http://127.0.0.1:8000/healthz
```

실행 상태와 SSE 를 프로세스 안에서 관리하므로 **워커는 1개**로 띄웁니다.
`UI_ENABLED=true` 면 내부 시험용 화면이 뜹니다 — `/ui/`(공고 → 실행 → 명세 승인), `/ui/interviews.html`(채용담당자 인터뷰).

## API

### 채용담당자 인터뷰

| 메서드 | 경로 | 설명 |
|---|---|---|
| `POST` | `/interviews` · `/interviews/from-posting` | 인터뷰 시작 (회사·직무명 입력 / 기존 공고에서) |
| `GET` | `/interviews/{id}` | 인터뷰 상태 |
| `POST` | `/interviews/{id}/messages` (`/stream`) | 대화 한 턴 (SSE 판 있음) |
| `POST` | `/interviews/{id}/context` · `/jd` · `/posting` | 팀 맥락 · 공고 초안 확인 · 공고 등록 |
| `GET` | `/interviews/{id}/posting-options` | 직군·업종 전체 선택지 |
| `POST` | `/interviews/{id}/project` | 프로젝트·실제 장애 사례 입력 |
| `POST` | `/interviews/{id}/trap` · `/success` | 처음 시도한 대응 · 성공 기준 |
| `POST` | `/interviews/{id}/incident/validate` · `/incident/confirm` · `/incident/source` | 사례·기준 답안 검증 · 확인 · 출처 선택(인터뷰 사례 / 공개 사례) |
| `GET` · `POST` | `/interviews/{id}/competencies` | 근거 있는 역량 조회 · 2~3개 선택 |
| `POST` | `/interviews/{id}/generate` | 공통 과제 명세 생성 |
| `POST` | `/interviews/{id}/answers` (`/{question_id}/draft`) | 짚은 질문 답 확인 (답 초안 받기) |
| `POST` | `/interviews/{id}/revise` | 앞 단계로 돌아가 고치기 |
| `POST` | `/interviews/{id}/approve` | 명세 판본 승인 |
| `PATCH` | `/interviews/{id}/drafts` | 단계별 임시 저장 |

### 평가 서비스 인계 (Bearer 토큰)

| 메서드 | 경로 | 설명 |
|---|---|---|
| `GET` | `/evaluation/specs` | 승인된 명세 판본 목록 |
| `GET` | `/evaluation/specs/{interview_id}/revisions/{revision}` | 판본 고정 전체 명세 |
| `GET` | `/evaluation/specs/{interview_id}/revisions/{revision}/candidate` | 지원자 문제 화면용 필드만 |
| `GET` | `/evaluation/specs/{interview_id}/revisions/{revision}/materials/{artifact_id}` | 요청한 자료 본문 |
| `GET` | `/evaluation/specs/{interview_id}/revisions/{revision}/report` | 문제·공고 |

### 명세 (지원자 이력서)

| 메서드 | 경로 | 설명 |
|---|---|---|
| `POST` | `/postings/suggest` | 새 공고 원문(`text` 또는 `file`) → 절 분리 + 직군·업종 후보 |
| `POST` | `/postings` | 확인한 직군·업종으로 임시 공고 생성 (`posting_id = prov-…`) |
| `GET` | `/postings` | 공고 검색 (`q`, `pilot_only`, `limit`) |
| `GET` | `/postings/{posting_id}` | 임시 공고 프로필 |
| `POST` | `/runs` | 실행 생성 (multipart: `posting_id`, `resumes[]`) → `202` + `run_id` |
| `GET` | `/runs?status=&company=&limit=` | 실행 목록 — 최근에 시작한 것부터 |
| `GET` | `/runs/{run_id}` | 실행 상태 (`running` · `awaiting_approval` · `done` · `rejected` · `failed`), 승인 대기 초안·요약 |
| `GET` | `/runs/{run_id}/events` | 진행 상황 SSE |
| `POST` | `/runs/{run_id}/approve` | 승인 결정으로 그래프 resume |
| `GET` | `/runs/{run_id}/spec` | 승인 확정본 (확정 전에는 404) |
| `GET` | `/healthz` | DB·온톨로지 버전·LLM 키 설정 여부 |

업로드 형식은 `.pdf` `.docx` `.hwpx` `.txt` 이고, 파일 1개당 기본 10 MB 까지 받습니다.
`revise` 일 때는 `revise_target` 으로 다시 만들 범위를 고릅니다: `common`(공통 과제) · `verification`(경험 검증 문항만) · `all`(기본).

> 자기소개서(`cover_letters[]`)는 기본 설정(`USE_COVER_LETTERS=false`)에서 저장·처리하지 않고 응답 `ignored` 로만 알립니다.
> 앱 자체에는 아직 인증이 없습니다. 사내망 밖에 둘 때는 nginx(TLS + Basic 인증)를 앞에 둡니다 — [`docs/deploy.md`](docs/deploy.md).

## 테스트

```bash
uv run pytest -q                    # 단위 테스트 (기본: pg·llm 제외)
uv run pytest -q -m pg              # PostgreSQL 통합 테스트 — TEST_DATABASE_URL 필요 (DATABASE_URL 과 달라야 함)
uv run pytest -q -m llm             # 실제 LLM API 스모크 — 비용 발생, 프롬프트·llm 변경 때만
node --test tests/ui/*.cjs          # 인터뷰 화면 스크립트
uv run ruff check . && uv run ruff format --check .
```

## 평가

`eval/` 에 단계별 채점 스크립트가 있습니다. 표본은 모두 가상 데이터·시범 공고이고 dev/test 로 나눠 씁니다.
리포트는 `eval/<단계>/reports/` 또는 `data/eval/`(git 밖)에 남습니다.

| 단계 | 명령 예 |
|---|---|
| 인터뷰 사례 대화 | `uv run python -m eval.interview_dialogue.run --split dev --out data/eval/dialogue` |
| 인터뷰 기준 답안 | `uv run python -m eval.interview_answer.run --out data/eval/interview-answer` |
| 입력 추출 | `uv run python -m eval.ingest.run_eval --split dev --show-misses` |
| 가명화 | `uv run python -m eval.pseudonymize.run_eval --split dev --show-misses` |
| 주장 추출 | `uv run python -m eval.claims.run_eval --split dev --models opencode:qwen3.8-flash` |
| 역량 검색 | `uv run python -m eval.retrieve.run_eval --split dev` · `eval.retrieve.run_select` · `run_overlap` |
| 새 공고 | `uv run python -m eval.postings.run_eval --split dev --llm` |
| 명세 | `eval.spec.run_draft` · `run_feature` · `run_slots` · `run_solo` · `run_trap_facts` · `run_fact_leak` · `compare_versions` |

LLM 을 부르는 평가는 비용이 듭니다. 절차와 기준치는 `.claude/skills/eval-harness/SKILL.md` 를 봅니다.

## 프롬프트

```
prompts/<task>/
  v1.md, v2.md, …   # 머리말(모델·설정·스키마·평가 결과·변경 이유) + 본문. 기존 버전은 고치지 않는다
  CURRENT           # 지금 쓰는 버전. 평가를 통과한 뒤에만 바꾼다
  PROMOTIONS.md     # 승격 기록
```

| task | 용도 |
|---|---|
| `recruiter_jd` | 담당자 답변 → 공고 초안 |
| `interview_incident` · `interview_incident_extended` | 사례 대화 — 다음 질문 또는 사례 초안 |
| `interview_answer` · `interview_answer_check` | 기준 답안 초안 · 별도 검토자 검증 |
| `interview_feature_seed` | 확인한 사례 → 기능형 재료 |
| `interview_targeted_answer` | 짚은 질문의 답 초안 |
| `draft_interview_task` | 인터뷰 기반 문항 |
| `extract_claims` | 이력서에서 검증할 주장 추출 |
| `select_competency` | 역량 후보 중 0~2개 선택 |
| `verify_overlap` | 공고 역량 → 지원자 주장 확인 |
| `draft_task` | 이슈형 공통 과제 서술 |
| `draft_feature_task` · `fix_feature_fields` | 기능형 공통 과제 서술 · 재요청 뒤 남은 '보이면 안 되는 말'만 부분 수리 |
| `draft_analysis_request` | 문제 분석 판 요청 글·요청자 지식 |
| `draft_slot` · `slot_questions` | 확장 슬롯 (공고 단위) · 지원자별 연결 문구·면접 확인 질문 |
| `segment_posting` · `suggest_field` | 새 공고 절 분리 · 직군·업종 추천 |
| `verify_task` | 경험 검증 문항 검사 |
| `judge_draft_task` · `judge_overlap` · `judge_trap_facts` · `judge_fact_leak` · `solve_task` · `solve_select` · `grade_solo` | 평가 전용 |

앱은 기동할 때 모든 `CURRENT` 프롬프트를 검증하고, 문제가 있으면 뜨지 않습니다. 규칙: `.claude/skills/prompt-registry/SKILL.md`.

## 디렉토리

```
src/task_spec/
  api/          FastAPI — 라우터(runs·postings·interviews·평가 인계), 업로드, 백그라운드 실행기, SSE, 임시 화면(static/)
  interview*.py 채용담당자 인터뷰 — 대화·사례·기준 답안·기능형 재료·저장소·스트리밍
  graph/        LangGraph — 명세 그래프, 체크포인터 (AsyncPostgresSaver)
  nodes/        파이프라인 노드 (ingest/, pseudonymize/, claims, retrieve, verify_overlap, compare, spec …)
  llm/          모델 호출 래퍼 — 재시도, 구조화 출력, 비용 기록, 인용 대조
  prompting/    프롬프트 레지스트리·조립·provenance
  ontology/     온톨로지 적재(load_pg)·읽기 전용 조회
  postings/     새 공고 절 분리·매칭·임시 공고 저장
  retrieve/     BM25·패턴 검색, 역량 선택
  spec/         공통 과제 골격·유형 선택·서술·검사·부분 수리, 문제 분석 판, 확장 슬롯, 공통 과제 저장
  starter/      직군 템플릿 manifest 읽기 등 명세 생성이 쓰는 일부
  resources/    유형 규칙(task_kind/), 가명화 사전(dicts/)
  schemas/      Pydantic 데이터 경계 (State, 명세, 승인, 인터뷰 등)
prompts/        프롬프트 버전 (위 참고)
templates/      직군 템플릿 manifest (<직군>/<스택>/vN/manifest.yaml + CURRENT)
incidents/      공개 사례 — 이슈형 원리·함정, 기능형 재료(feature 블록) (지원자 데이터 아님)
eval/           평가 스크립트·리포트
tests/          pytest·화면 스크립트 테스트 (가상 데이터만)
docker/         api · db · nginx 컨테이너
docs/           인터뷰·평가 인계 문서, 배포 가이드, 설계 문서(design/), 데모(demo/), 예시(examples/)
data/           git 밖 — 원본·가명화본·실행 결과·온톨로지 산출물·시크릿
```

## 설계 문서

| 문서 | 내용 |
|---|---|
| [`recruiter-interview.md`](docs/recruiter-interview.md) | 채용담당자 인터뷰 진행 순서와 평가팀 인계 |
| [`evaluation-team-api.md`](docs/evaluation-team-api.md) | 평가 서비스 연동 API 계약 |
| [`interview-concepts/`](docs/design/interview-concepts/README.md) | 인터뷰 화면 시안 |
| [`task-spec-schema.md`](docs/design/task-spec-schema.md) | 과제 명세 스키마 (SSOT — `schemas/domain.py` 와 같은 PR 에서 고침) |
| [`feature-task-backend.md`](docs/design/feature-task-backend.md) | 기능 개발형 공통 과제 — 유형 선택, 숨은 요구, 두 단계, 평가 |
| [`analysis-stage.md`](docs/design/analysis-stage.md) | 기능형 1단계에 문제 분석 합치기 — 진행자/AI 두 채널, 한도 없음 |

## 배포

API·DB·nginx 를 rootless podman 으로 올리는 절차는 [`docs/deploy.md`](docs/deploy.md), 규칙은 `.claude/skills/deployment/SKILL.md` 에 있습니다.

## 개발 규칙

- 기본 브랜치에 직접 커밋하지 않습니다. 브랜치에서 작업하고 PR 로 합칩니다.
- 커밋 메시지는 Conventional Commits(한국어)를 따릅니다. 규칙은 `.claude/agents/git-committer.md`.
- `from __future__ import annotations`, 타입 힌트 필수, 노드 간 데이터는 `schemas/` 의 Pydantic 모델로 주고받습니다.
- 로그에는 원문이나 가명화 매핑을 남기지 않습니다 (id·해시·길이만).
- Claude Code 스킬·에이전트·훅 목록: [`docs/claude-config-catalog.md`](docs/claude-config-catalog.md)
