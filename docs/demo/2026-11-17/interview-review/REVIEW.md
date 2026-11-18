# 사례·답안 확인 화면 간소화

사용자 요청에 따라 사례 단계의 담당자 확인 영역·확인 체크박스·확인자 이름을 제거했다. 하단 ‘다음’으로 이 사례를 선택해 평가 역량 단계로 진행한다.

## HR 담당자에게 보여주는 순서

1. 실제 문제와 확인한 원인: 인터뷰의 사실관계와 맞는지 판단한다.
2. 해결 방법과 성공 기준: 어떤 조치·결과를 정답으로 인정하는지 읽는다. 재현 조건·지켜야 할 조건·검증 방법·인정할 대안을 자연어 항목으로 표시한다.
3. 첫 대응의 실패 근거: 그럴듯한 대응이 이 조건에서 실패하는 이유와 올바른 판단 기준을 읽는다. 인터뷰에서 확인하지 못한 대응은 가상 대응으로 명시한다.
4. 보완할 사실: 추가 질문·검토 문제를 앞쪽에 표시한다. 불확실한 수치를 임의로 완성하지 않는다.

사례 화면의 JSON 보기·다운로드를 제거했다. 사례·답안 편집, 세부 검토 근거와 인터뷰 원문은 접힌 영역에 두었다. 검토 근거는 원문 대조 결과이며 실제 시스템 실행 시험과 구분해 표시한다.

## 연결과 보존

- `POST /interviews/{id}/incident/confirm`은 reviewer 생략을 허용한다. 기존 API 클라이언트가 제공하는 이름은 계속 받을 수 있다.
- 이름 없는 진행은 시각·업무 판본·사례 지문만 남긴다. 가짜 확인자를 생성하지 않는다.
- 검증 통과·사례 판본 일치 검사는 유지한다. 수정한 답안은 다시 검토해야 진행할 수 있다.
- 저장된 사례 JSON의 네 필드·기존 파이프라인·최종 과제 승인 단계는 유지한다. 이전 화면의 이름/체크 값은 초안에서 정리하고, 사례 텍스트·답안·선택 역량은 보존한다.
- 원래 가상 사례는 revision 8, 검증 통과, 사례 사용 전 상태로 유지했다. 실제 브라우저 진행 검증은 별도 복제 사례로 수행하고 테스트 행을 정리했다.
- 원본 작업 트리의 85개 파일 해시가 유지되는 것을 확인했다. 작업은 통합 작업 트리에서 수행했다.

## 확인 결과

- Node UI·단계 회귀 테스트 26개 통과: 확인 양식 제거, JSON 미노출, 검토 순서, 수정 시 재검토, 임시 저장·스트리밍 유지, 가상 대응 구분.
- 사례·기준 답안 API 테스트 30개 통과: 이름 없는 진행, 수정 답안 차단, 판본 기록, 기존 호출 호환.
- PostgreSQL 생성 파이프라인 3개 통과: 공개 사례·기존 이름 제공 호출·이름 없는 인터뷰 사례의 생성 및 승인 인계.
- 실제 브라우저: 이름·체크 입력 없이 다음을 눌러 평가 역량 선택으로 이동했다. 원래 사례의 화면에는 체크박스·이름·JSON이 없고 다음 버튼이 활성화되어 있다.
- 데스크톱 1280×900과 모바일 390×844에서 확인했다. 모바일 본문 14px, 가로 넘침 없음.
- Ruff, JavaScript 구문 검사, diff 공백 검사 통과.
- 전체 pytest: 1,765 passed, 9 failed, 46 deselected. 실패 9개는 이전과 같은 Mac의 Noto CJK 글꼴 누락에 따른 PDF/OCR 테스트다. 로컬 로그: `data/interview-review-pytest.log`.

외부 LLM을 이번 UI 변경에서 다시 호출하지 않았다. 기존 검증 기록과 가짜 모델을 이용한 계약·DB 연결을 확인했다. 운영 배포·원래 사례의 사용 확정·과제 승인은 실행하지 않았다.

## 주요 변경 파일

- DESIGN.md, docs/recruiter-interview.md
- src/task_spec/api/static/interviews.js
- src/task_spec/api/static/interviews.css
- src/task_spec/api/static/interview-flow.js
- src/task_spec/api/routers/interviews.py
- tests/ui/interview_posting_search.test.cjs
- tests/ui/interview_flow.test.cjs
- tests/api/test_interview_incident.py
- tests/api/test_interview_generation_pg.py

## 화면

- [데스크톱](/Users/gimseonjae/Documents/Workspaces/p1-task-spec-integration/docs/demo/2026-11-17/interview-review/desktop.png)
- [전체 검토 문서](/Users/gimseonjae/Documents/Workspaces/p1-task-spec-integration/docs/demo/2026-11-17/interview-review/full-review.png)
- [모바일](/Users/gimseonjae/Documents/Workspaces/p1-task-spec-integration/docs/demo/2026-11-17/interview-review/mobile.png)
