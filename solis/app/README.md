# 애플리케이션 계층

애플리케이션 계층은 상위 `solis/` 디렉터리의 런타임 자료를 다룹니다.
가져온 프롬프트·스킬·디자인 시스템 파일을 직접 수정하지 않습니다.

| 패키지 | 역할 |
|---|---|
| `prompts/` | 기본 프롬프트와 작업 컨텍스트 선택·조합 |
| `skills/` | 스킬 색인·검색·중복 제거·정렬 |
| `retrieval/` | 카탈로그 메타데이터 검색 및 후보 순위화 |
| `routing/` | 요청을 의도와 실행 계획으로 변환 |
| `adapters/` | 런타임 컨텍스트를 백엔드 형식으로 변환 |
| `runtime/` | 디자인 시스템·capability 확인 및 실행 컨텍스트 구성 |
| `safety/` | 우선순위·주입·권한·충돌 검사 |
| `audit/` | 선택·로드·건너뜀·차단 결과 기록 |

각 계층의 책임은 좁게 유지합니다. discovery는 후보를 고르고, routing은
계획을 만들며, runtime은 로드와 실행을 담당합니다. safety는 모든 경계에서
작업을 거부할 수 있고, audit는 별도의 라우터가 아니라 결정 근거만 기록합니다.

`safety/scan.py`는 선택된 스킬이 composer나 executor에 전달되기 전에
읽기 전용 휴리스틱 검사를 수행합니다. 입력을 다음 상태로 분류하고
`verified`, `review_required`, `restricted`, or `blocked`, and records the
matching category, line, excerpt, and reason.

`runtime/execution.py`는 의도 분석부터 스킬 계획·안전성 검사·capability
선택·디자인 시스템 확인·프롬프트 조합까지 준비 lifecycle을 조정합니다.
준비된 컨텍스트에서 멈추며 모델과 도구 호출은 별도 adapter의 책임입니다.

`safety/autoload.py`는 자동 로딩 정책을 적용합니다. 안전한 읽기 중심 계획은
자동 로드할 수 있고, 위험하거나 외부 변경을 일으키는 계획은 확인이 필요하며,
차단된 계획은 로드할 수 없습니다.

`evaluation/scenarios.py`에는 discovery·정렬·설명 가능한 사유·lifecycle
상태·prompt injection 차단을 검증하는 결정적 회귀 시나리오가 있습니다.
평가 스위트는 컨텍스트만 준비하며 모델이나 외부 도구를 호출하지 않습니다.

`runtime/capabilities.py`는 요청 산출물·입력 파일 형식·계획된 스킬을
capability 메타데이터에 연결합니다. 지원되지 않는 산출물과 승인 필요 여부를
보고하지만 도구를 호출하거나 권한을 부여하지는 않습니다.
