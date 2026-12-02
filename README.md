# Evolve Design

한 문단의 제품 브리프에서 요구사항, 아키텍처 결정 기록(ADR), 상세 설계를 작성하고 함께 개정하는 스킬입니다. **Claude Code, OpenCode, Codex**에서 같은 설계 절차와 문서 추적 검사기를 사용합니다. 기존 설계를 바꿀 때는 채택된 부모 문서 세트를 이어받고, 변경된 결정이 상세 설계 본문과 검증 기준에 반영됐는지 확인합니다.

## 설치

### Claude Code · OpenCode

Node.js 22.20 이상과 Git이 설치된 환경에서, 스킬을 사용할 프로젝트의 루트에서 해당 명령을 실행하세요. 두 도구에서 함께 쓰려면 한 명령에 `-a claude-code opencode`를 지정하세요. 계정의 모든 프로젝트에서 쓰려면 `-g`를 추가하세요. [설치 CLI 안내](https://github.com/vercel-labs/skills#install-a-skill)

```bash
# Claude Code
npx --yes skills@1.10.0 add https://github.com/panicdna/rqdm_skill/tree/v0.2.0/skills/evolve-design -a claude-code -y

# OpenCode
npx --yes skills@1.10.0 add https://github.com/panicdna/rqdm_skill/tree/v0.2.0/skills/evolve-design -a opencode -y
```

- **Claude Code**에서 새 대화를 열고 `/evolve-design 예약 도서 수령 알림을 설계해 줘`라고 입력하세요. [Claude Code 스킬 문서](https://code.claude.com/docs/en/skills)
- **OpenCode**에서 새 대화를 열고 `evolve-design 스킬을 사용해서 예약 도서 수령 알림을 설계해 줘`라고 입력하세요. [OpenCode 스킬 문서](https://opencode.ai/docs/skills/)

### Codex

Codex 대화에서 다음 한 줄을 입력하세요.

```text
$skill-installer https://github.com/panicdna/rqdm_skill/tree/v0.2.0/skills/evolve-design 에 있는 스킬을 설치해 줘.
```

설치 후 새 대화에서 `$evolve-design 예약 도서 수령 알림을 설계해 줘`라고 입력하세요.

## 처음 설계할 때

```text
도서관 예약 도서의 수령 알림을 설계해 줘. 수령 시간이 바뀌면 새 안내가 필요하고, 같은 변경 알림이 두 번 전달돼도 안내는 한 번만 생성돼야 해. design/에 요구사항, ADR, 상세 설계의 초안을 작성해 줘.
```

[예시 브리프](examples/pickup/brief.md)에서 [인수 기준](examples/pickup/requirements.md), [설계 결정](examples/pickup/adr.md), [상세 설계](examples/pickup/design_spec.md)까지 연결한 작은 예제가 있습니다.

## 기존 설계를 바꿀 때

```text
design/의 채택된 문서 세트를 이어받아 줘. 새 요구는 며칠 뒤 이전 알림이 재전달돼도 생성 이력이 늘지 않아야 한다는 거야. 영향을 받는 AC와 결정을 식별하고, ADR과 상세 설계의 기존 처리 절·검증 사례를 함께 갱신해 줘.
```

## 검증

저장소를 내려받았다면 Python 3.8 이상에서 다음 명령으로 예시의 문서 연결을 확인할 수 있습니다.

```bash
python3 skills/evolve-design/scripts/check_decision.py examples/pickup --adr ADR-001 --ac AC-001 --ac AC-002
```

검사기는 AC가 요구사항과 해당 ADR 본문에 있고, 상세 설계가 그 ADR을 참조하는지 확인합니다. 상태 전환의 정확성은 실제 사례나 프로젝트 테스트로 검증합니다. 두 Reviewer를 비교하려면 비교할 부모, 바꿀 지침, 구현·평가 범위를 함께 지정하세요. [Reviewer 비교 지침](skills/evolve-design/references/reviewer-comparison.md)
