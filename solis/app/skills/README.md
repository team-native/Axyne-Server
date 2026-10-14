# 스킬 discovery

`normalize.py`는 각 `SKILL.md`를 메타데이터로 변환합니다. `registry.py`는
해당 메타데이터를 검색해 순위가 매겨진 후보를 반환하며, 스킬 지침을
로드하거나 실행하지 않습니다.

Example:

```python
from app.skills.registry import SkillRegistry

registry = SkillRegistry()
candidates = registry.search(
    "create a design system",
    outputs={"design_system"},
)
```

현재 단계의 discovery는 의도적으로 자문 역할만 담당합니다. 실제 로드·의존성
정렬·충돌 해결·실행은 이후 런타임 계층의 책임입니다.
