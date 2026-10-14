# 런타임 디자인 시스템

이 디렉터리에는 `design`과 `design-system` 아티팩트 정의가 있습니다.
토큰·템플릿·컴포넌트 규칙·아티팩트 구조를 제공하므로 일반 스킬과 분리합니다.

`app/runtime/design_system.py`는 번들 정의와 프로젝트의
`project/design-system.json` 또는 `tokens.json`을 확인합니다. 프로젝트
디자인 시스템이 번들 정의보다 우선하며, README와 토큰은 참조 컨텍스트로만
노출하고 디자인 시스템 파일을 실행하지 않습니다.
