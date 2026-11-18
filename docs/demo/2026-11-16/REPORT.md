# 채용 인터뷰 기준 답안 통합 검증

- 브랜치: `feature/interview-materials-integration`
- 통합 기준: `origin/main` `d62f8291ded17f6f4528fca83954994a5b8d012c` (2026-11-16 KST 재확인)
- 작업 경로: `/Users/gimseonjae/Documents/Workspaces/p1-task-spec-integration`
- 기존 인터뷰 브랜치와 로컬 main의 HEAD는 유지했고, 원본 작업 파일 85개의 SHA-256이 기존 스냅샷과 일치했다.

## 적용 흐름

기존 공고 불러오기 → 사례 인터뷰 → 실패한 첫 대응 → 성공 기준 입력 → LLM 기준 답안 정리 → 사례·답안 담당자 확인 → 역량 선택 → 과제·가상 자료·결과 루브릭 생성 → 담당자 최종 승인.

D안 다크·앰버 UI와 9단계 진행 표시를 적용했다. JSON 항목은 `case_id`, `interview_text`, `answer_text`, `is_trap` 순서다. 한 실제 사건에 정상 기록 한 개와 선택적인 실패 시도 한 개를 둔다. 로그·지표 첨부는 MVP에서 제외한다.

## 자동 검증

- 전체 비PG·비LLM 테스트: 1,687개 통과, 9개 실패, 43개 제외. 실패는 모두 기존 PDF/OCR 테스트가 고정된 Linux 글꼴 경로 `/usr/share/fonts/google-noto-cjk/NotoSansCJK-Regular.ttc`를 이 Mac에서 찾지 못한 경우다.
- 추가한 이전 작업본 호환 테스트를 포함한 기준 답안 API 테스트: 8개 통과.
- 별도 테스트 DB를 사용하는 인터뷰 생성·공고·승인·평가팀 인계 통합 테스트: 4개 통과. 답안의 승인 명세 보존, provenance 전달, 지원자 응답에서 답안 제외를 확인했다.
- Ruff 검사·변경 Python 포맷 검사, JavaScript 구문 검사, `git diff --check` 통과.

## 실제 LLM·브라우저 검증

`http://127.0.0.1:8876`의 일반 어드민 API를 별도 테스트 DB에 연결했다. 기존 `smilegate_2026#004` 공고를 불러온 후 **실제 회사 사고가 아닌 명시적인 가상 사례**를 입력했다.

- 추가 질문으로 실패한 첫 대응을 확인했다.
- 성공 조건 다섯 항목을 입력하고 `interview_answer@1`을 실제 호출했다.
- 정상 사례와 실패한 시도에 기준 답안이 각각 연결됐고, 담당자가 수정한 답안·사례를 함께 확인하는 동작을 검증했다.
- 확인된 사례 JSON은 [confirmed-incident.json](confirmed-incident.json)에 보관했다. 이 파일의 테스트 확인 기록은 실제 회사 담당자의 승인이 아니다.
- 390px 모바일에서 문서 폭이 390px로 유지되고, 가로 진행 목록이 현재 단계를 가운데에 표시하는 것을 확인했다.

실제 LLM 생성은 HTTP 200으로 완료됐다. 공통 과제 한 개, 확장 과제 세 개, 과제별 결과 루브릭 네 개가 생성됐고 각 배점 합계는 100점이다. 확인된 답안과 `interview_answer@1` provenance가 명세에 보존됐다. 결과는 [generated-spec.json](generated-spec.json)에 보관했으며 최종 승인 전 과제 검토 상태로 두었다. 생성 중 한 확장 과제는 기존 재요청 루프로 복구됐다.
