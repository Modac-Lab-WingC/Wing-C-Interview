# 승격 기록

## 2026-11-17 — v1 → v2

- 적용 요청: 사용자의 즉시 메시지 표시·응답 스트리밍·구체적인 후속 질문 구현 요청.
- SHA256: `489a36ccbe7341657af649dd0adff148381b51dfc9de0c8fca56c20bc78dc3fb`. 기존 v1은 수정하지 않음.
- 모델: opencode:qwen3.8-flash, 동일 모델·설정에서 v1/v2 비교. 프롬프트 지시문과 compact 스키마만 변경.
- 고정 가상 입력: dev 3건, test 3건. test는 승격 판단 때 두 버전으로 한 번씩 실행.
- dev 판정 충족: v1 2/3, v2 3/3. test 판정 충족: v1 3/3, v2 3/3.
- 판정: 누적 인용 유지, 확인한 항목 재질문 방지, 사례 맥락을 짚는 질문, 미확인 원인 생성 방지, 완성 사례 구조화.
- 후속 질문 5건 모두 실제 모델 조각을 10~22회 전송. v2 첫 질문 조각은 6.6~13.7초, v1은 질문이 첫 필드가 아니어서 조각 전송 없음. 완성 사례 1건은 질문 없이 다음 단계로 이동.
- 결과: `data/eval/interview-dialogue-dev/summary.json`, `data/eval/interview-dialogue-test/summary.json` (git 제외). 이 수치는 소규모 회귀 확인이며 일반적인 정확도·지연 보장이 아님.
- 영구 보고서: `docs/demo/2026-11-17/STREAMING_REPORT.md`.

## 2026-11-17 — v2 → v3

- 같은 사용자 요청의 실제 화면 검증에서 확인된 추정·답변 유도 문구를 보완. 확인한 사실과 다음 질문만 1~2문장으로 표시.
- SHA256: `ecc47342cf172666d5aa40ead49022271078c389a7a5be47e5f91d09333d8c41`. v1·v2 파일은 그대로 보존.
- dev 3건: v2 3/3, v3 3/3. 새 test_v3 2건(기존 test와 분리): v2 2/2, v3 2/2. 새 test는 두 버전으로 한 번씩 실행.
- 미확인 원인 생성 방지·누적 근거·맥락 있는 후속 질문을 확인. 표본 질문을 직접 검토해 원인 후보 나열과 긴 예고 문장이 제거된 것을 확인.
- 결과: `data/eval/interview-dialogue-v3-dev/summary.json`, `data/eval/interview-dialogue-v3-test/summary.json` (git 제외).
