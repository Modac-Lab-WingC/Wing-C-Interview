# Design

## Source of truth
- Status: Draft — HTML 시안 4개 중 사용자 선택 대기.
- Last refreshed: 2026-11-15
- Primary product surfaces: 채용담당자 인터뷰, 사례 확인, 과제 검토·승인.
- Evidence reviewed: `docs/recruiter-interview.md`, `src/task_spec/api/static/interviews.{html,js}`, `src/task_spec/api/static/app.css`.

## Brand
- Personality: 차분하고 명료한 채용 업무 도구. 각 시안은 사이트 공통 브랜드 영역 없이 인터뷰 본문만 비교한다.
- Trust signals: 확인한 사실, 담당자의 명시적 확인, 수정 이력, 다음 단계 안내.
- Avoid: 추정 소요 시간, 근거 없는 정확도, 내부 ID·JSON을 주 화면에 노출.

## Product goals
- Goals: 현재 위치·다음 할 일·남은 흐름을 바로 이해하고 한 번에 한 결정을 마친다.
- Non-goals: 시안 선택 전 기존 서비스 교체, 실제 데이터 저장·서버 연동.
- Success signals: 7단계 위치 식별, 사례의 미확인 사실 발견, 명시적 확인 후 진행.

## Personas and jobs
- Primary personas: 채용담당자, 현업 인터뷰 담당자, 최종 승인자.
- User jobs: 채용 맥락 설명 → 공고 확인 → 사례 구체화 → 평가 역량·과제 확인 → 승인.
- Key contexts of use: 데스크톱 업무 환경 중심, 작은 화면에서 검토·진행 가능.

## Information architecture
- Primary navigation: 없음. 사이트 공통 헤더·푸터·메뉴 없이 인터뷰 컴포넌트만 표시한다.
- Core routes/screens: 채용 방향 → 공고 확정 → 사례 인터뷰 → 사례 확인 → 역량 선택 → 과제 검토 → 최종 승인.
- Content hierarchy: 전체 진행 상태, 현재 할 일, 입력·검토 본문, 근거·도움말, 다음 행동.
- 단계 매핑: brief / jd_review·posting_review / project·incident_interview / incident_review / competencies / task_review(질문·루브릭 포함) / 승인 확인·approved.

## Design principles
- 배송 추적처럼 완료·현재·대기를 텍스트와 아이콘으로 함께 구분한다.
- 현재 단계에 주 행동 하나를 두고, 이전 정보는 보조 영역에서 확인한다.
- 사이트 공통 탐색은 제외하고 전체 진행 단계와 인터뷰 본문에 집중한다. B의 왼쪽 영역에는 단계 타임라인만 둔다.
- 부족한 사실을 추가 질문으로 확인하고, 사례와 과제를 자동 확정하지 않는다.
- 로그·지표 첨부는 내부 근거와 지원자 제공 자료를 구분하고, 공개 대상 자료의 이름·내용을 담당자가 확인해야 다음 단계로 진행한다.
- Tradeoffs: A는 집중과 단순함, B는 대화의 자연스러움, C는 검토 밀도, D는 기존 어드민과의 일관성에 우선순위를 둔다.

## Visual language
- Color: A 민트·짙은 녹색 / B 따뜻한 회백색·테라코타·잉크색 / C 회백색·코발트 / D 기존 어드민의 #111317·#191C21·#E8B05E.
- Typography: 시스템 산세리프, 명확한 크기·굵기 계층. 외부 웹폰트 없음.
- Spacing/layout rhythm: 4px 단위, 본문 16px, 행간 1.6 이상.
- Shape/radius/elevation: A 16–24px / B 12–20px / C 8–12px / D 컨트롤 6px·패널 10px, 그림자 최소화.
- Motion: 짧은 상태 전환, reduced-motion 존중.
- Imagery/iconography: 인라인 SVG 선형 아이콘, 장식 이미지 없이 실제 흐름에 집중.

## Components
- Existing components to reuse: 기존 필드·버튼·확인 패턴의 의미. D는 기존 app.css의 다크 토큰, 시스템 폰트, 6px 입력·버튼 모서리와 10px 패널 모서리를 계승한다.
- New/changed components: 전체 단계 추적기, 현재 상태 배너, 대화 입력, 사례 요약, 검토 체크리스트, 근거 자료 첨부·공개 범위 확인.
- Variants and states: 완료·현재·대기, 입력 중·오류·생성 중·확인 완료.
- Token/component ownership: 시안 CSS에 한정. 선택 전 기존 app.css 변경 없음.

## Accessibility
- Target standard: WCAG AA를 목표로 대비·키보드·의미 구조 확인.
- Keyboard/focus behavior: 실제 button·label·form 사용, 명확한 focus-visible, 단계 전환 시 제목으로 초점 이동.
- Contrast/readability: 기본 텍스트의 높은 대비, 색상만으로 상태를 구분하지 않음.
- Screen-reader semantics: nav·ol, aria-current=step, 진행률 progressbar, 상태 live region.
- Reduced motion and sensory considerations: prefers-reduced-motion 지원.

## Responsive behavior
- Supported breakpoints/devices: 1280px 데스크톱, 900px 태블릿, 390px 모바일.
- Layout adaptations: 보조 패널은 아래로, 수평 단계 목록은 자체 영역에서 가로 스크롤.
- Touch/hover differences: 44px 터치 영역, hover 없이 모든 행동 접근 가능.

## Interaction states
- Loading: 생성 상태를 표시하고 중복 실행 방지.
- Empty: 질문과 입력 예시 제공, 빈 필수 입력은 진행 전 안내.
- Error: 입력 바로 옆에서 보완 안내, 작성 내용 유지.
- Success: 완료한 단계에 체크, 다음 단계와 산출물 안내.
- Disabled: 필요한 확인·선택이 완료될 때까지 주 행동 비활성화.
- Offline/slow network: 시안은 네트워크 호출 없이 동작. 실제 연동은 선택 후 설계.

## Content voice
- Tone: 정중하고 간결한 실무 한국어.
- Terminology: 사례·확인·검토·승인, 채용담당자가 이해하는 역량 이름.
- Microcopy rules: 현재 필요한 정보와 그 이유를 짧게 설명. 출고·배송은 진행 UI의 참고 방식으로만 사용.

## Implementation constraints
- Framework/styling system: 빌드 없는 HTML·CSS·JavaScript, 외부 의존성 없음.
- Design-token constraints: 네 방향의 색·레이아웃을 독립적으로 비교.
- Performance constraints: 외부 요청·대형 이미지 없음. 예시 데이터는 메모리에서만 유지.
- Compatibility constraints: file://에서 열 수 있으며 API·인증·실제 저장은 연결하지 않음.
- Test/screenshot expectations: 모든 단계 이동, 사례 답변, 역량 선택 제한, 승인 체크, 데스크톱·모바일 확인.

## Open questions
- [ ] 사용자: A·B·C·D 중 기본 방향 선택 또는 조합. 선택 후 실제 서비스 적용 범위 확정.
