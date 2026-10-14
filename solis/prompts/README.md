# 런타임 프롬프트

다음 파일은 런타임 세션에서 사용하는 프롬프트입니다.

- `chat.md`: general chat session
- `design.md`: visual design session
- `work.md`: knowledge-work session
- `cli.md`: repository and command-line session

프롬프트 선택과 모델 적응은 Solis 런타임의 책임입니다. 이 파일들을 무조건
이어 붙이거나 검증된 외부 문서로 취급하지 않습니다.

`app/prompts/composer.py`는 다음 우선순위로 제한된 실행 컨텍스트를 구성합니다.
`chat.md` is the foundation; a registered project adds `work.md`; `cli.md`
adds the CLI layer on top of `chat.md` and `work.md`; `design.md` is an
additional design layer on top of the applicable dependency stack. Backend
rules, design-system context, selected skill instructions, task context, user
request, and tool permissions follow the prompt stack. It records loaded paths
and warnings, and rejects unknown profiles.
