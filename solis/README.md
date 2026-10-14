# Solis

Solis는 에이전트 하네스의 원본 자료를 색인하고 실행 컨텍스트를 준비하는
런타임 영역입니다.

`prompts/`, `skills/`, `design-systems/` 아래의 런타임 자료를 색인하며,
시스템 프롬프트·디자인 시스템·스킬·도구 선언을 원본 파일을 수정하지 않고
기록합니다.

카탈로그 생성:

```bash
python3 -m app.ingest
```

생성된 카탈로그는 `solis/catalog/generated.json`에 저장됩니다.

정규화된 스킬 메타데이터 생성:

```bash
PYTHONPATH=solis python3 -m app.skills.normalize
```

정규화된 스킬 카탈로그는 `solis/catalog/skills.json`에 저장됩니다.

## 런타임 구조

```text
solis/
  app/
    prompts/       # 프롬프트 선택 및 조합
    skills/        # 스킬 탐색 및 의존성 정렬
    retrieval/     # 카탈로그 검색 및 순위화
    routing/       # 요청 의도 및 실행 계획
    adapters/      # 백엔드별 형식 변환
    runtime/       # 실행 컨텍스트 구성
    safety/        # 우선순위·주입·권한 검사
    audit/         # 로드 및 실행 근거 기록
  catalog/         # 생성된 런타임 메타데이터
  prompts/         # 선택 가능한 기본 프롬프트
  skills/          # 도메인별 런타임 스킬
  design-systems/  # 디자인 시스템 컨텍스트
  tools/           # 도구 메타데이터
  tests/           # 계층별 집중 테스트
```

원본 디렉터리와 애플리케이션 계층은 분리되어 있습니다. 런타임 코드는
원본을 읽고 조합하지만 원본 파일을 다시 쓰지 않습니다.
