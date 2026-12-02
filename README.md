# Evolve ADR

제품 브리프 한 문단을 주면 **요구사항, 아키텍처 결정 기록(ADR), 상세 설계**를 작성하고 개선 후보를 검증합니다. Claude Code, OpenCode, Codex에서 같은 RQGM 실행기를 사용합니다. L5에서 바뀌는 대상은 **다음 설계를 검토하는 Reviewer의 판단 지침**입니다.

## evolve-adr를 호출하면

1. 실행기가 브리프에서 개발용 사례, 최종 보류 사례, 정답이 있는 Reviewer 판별 사례를 먼저 확정합니다. Architect는 첫 설계 세트를 만듭니다. 기존 설계를 주면 그것을 첫 부모로 사용합니다.
2. Reviewer가 부모 설계의 빈틈을 진단하고 Architect가 관련 ADR과 상세 설계 본문을 함께 개정합니다. 고정된 개발 사례 중 새로 통과한 사례가 있고 기존 통과를 모두 지킨 후보를 다음 부모로 채택합니다.
3. 중간 점검에서 모델은 앞선 진단과 평가 기록을 바탕으로 Reviewer 지침 자체를 다시 씁니다. 기존·후보 Reviewer는 같은 설계 조각들을 별도 세션에서 판정합니다. 실행기는 미리 확정한 정답과 대조해 더 많이 맞힌 새 지침만 채택합니다. **다음 라운드의 진단에 실제로 채택된 지침을 넣습니다.**
4. 기본 두 라운드 후 첫 설계와 채택된 설계를 보류 사례로 평가합니다. 결과 폴더에 세 문서와 채택 이력을 남깁니다. 동점이나 회귀로 부모가 유지될 수 있습니다.

평가는 문서에서 찾은 근거를 대상으로 합니다. 브리프만 제공한 경우 평가 사례와 정답도 모델이 작성합니다. 별도 세션들은 기본적으로 같은 백엔드를 사용합니다. 실제 구현 동작이나 다른 과제에서도 개선되는지는 별도 시험으로 확인해야 합니다.

## 설치

### Claude Code · OpenCode

Node.js 22.20 이상과 Git이 설치된 환경에서, 스킬을 사용할 프로젝트의 루트에서 해당 명령을 실행하세요. 두 도구에서 함께 쓰려면 한 명령에 `-a claude-code opencode`를 지정하세요. 계정의 모든 프로젝트에서 쓰려면 `-g`를 추가하세요. [설치 CLI 안내](https://github.com/vercel-labs/skills#install-a-skill)

```bash
# Claude Code
npx --yes skills@1.10.0 add https://github.com/panicdna/rqdm_skill/tree/v0.4.0/skills --skill evolve-brief evolve-adr -a claude-code -y

# OpenCode
npx --yes skills@1.10.0 add https://github.com/panicdna/rqdm_skill/tree/v0.4.0/skills --skill evolve-brief evolve-adr -a opencode -y
```

- **Claude Code**에서 새 대화를 열고 `/evolve-adr 예약 도서 수령 알림을 설계해 줘`라고 입력하세요. [Claude Code 스킬 문서](https://code.claude.com/docs/en/skills)
- **OpenCode**에서 새 대화를 열고 `evolve-adr 스킬을 사용해서 예약 도서 수령 알림을 설계해 줘`라고 입력하세요. [OpenCode 스킬 문서](https://opencode.ai/docs/skills/)

### Codex

Codex 대화에서 다음 한 줄을 입력하세요.

```text
$skill-installer GitHub 저장소 panicdna/rqdm_skill의 v0.4.0 태그에서 skills/evolve-brief와 skills/evolve-adr 두 스킬을 설치해 줘.
```

설치 후 새 대화에서 `$evolve-adr 예약 도서 수령 알림을 설계해 줘`라고 입력하세요.

v0.3.1에서 스킬 이름이 `evolve-design`에서 `evolve-adr`로 바뀌었습니다. 이전 버전을 사용했다면 개인 수정 사항을 보관하고, 기존에 설치한 범위(프로젝트 또는 계정)에서 `evolve-design`을 제거한 뒤 위 주소로 새 버전을 설치하세요.

## 아이디어를 브리프 파일로 작성하기

[`evolve-brief`](skills/evolve-brief/SKILL.md)는 브리프 작성 전용 스킬입니다. 위 설치 명령으로 두 스킬을 함께 설치할 수 있습니다.

설치 후 새 대화에서 아이디어를 한 문단으로 전달하세요. Claude Code에서는 `/evolve-brief`로 호출합니다.

```text
$evolve-brief 팀원이 공유받은 워크플로를 개인화한 뒤에도 원작자의 업데이트를 받고 싶어. 서로 다른 단계를 수정했다면 두 변경이 모두 남아야 해. 같은 단계를 수정했을 때의 처리는 미정이야.
```

프로젝트 루트에 `brief.md`가 생깁니다. 다른 위치를 원하면 요청에 경로를 적으세요. 브리프의 **탐색 제안**에는 사용 환경을 바꿨을 때 시도할 대안과 그 가치를 확인할 방법이 담깁니다. 특정 방향이 궁금하면 “교대 근무처럼 여러 사람이 한 단말을 쓰는 환경에서도 살펴봐 줘”처럼 덧붙이세요.

브리프의 기대 결과와 미결 질문을 검토한 뒤, 설계를 진행할 때는 설치한 `evolve-adr`를 호출하세요.

```text
$evolve-adr brief.md를 읽고 요구사항, ADR, 상세 설계를 작성해 줘.
```

## 브리프로 실행하기

Python 3.8 이상과 로그인된 해당 도구의 CLI가 필요합니다. 스킬을 호출한 뒤 다음처럼 브리프만 전달하세요.

```text
도서관 예약 도서의 수령 시간이 바뀌면 새 안내가 필요해. 같은 변경을 두 번 전달해도 안내는 한 건이어야 하고, 나중에 발생한 다른 변경은 새 안내로 남아야 해. 이 브리프로 설계를 개선해 줘.
```

터미널에서도 배포 저장소 루트에서 같은 실행기를 사용할 수 있습니다.

```bash
python3 skills/evolve-adr/scripts/rqgm.py --brief examples/pickup/brief.md --out design-run --backend codex
```

`--backend`는 `codex`, `claude`, `opencode` 중 선택합니다. `--model`로 해당 CLI의 모델을 지정할 수 있습니다. 단계마다 브리프와 필요한 문서를 선택한 백엔드에 보냅니다. 기본 2라운드는 형식 재시도 제외 **13~14회** 모델을 호출합니다. `--rounds N`으로 2라운드 이상 설정할 수 있습니다. 중단된 실행은 같은 명령으로 재개합니다.

| 결과 경로 | 내용 |
|---|---|
| `design-run/result/` | 채택된 `requirements.md`, `adr.md`, `design_spec.md` |
| `design-run/result/summary.json` | 부모·자식 선택, 라운드별 Reviewer, 설계의 개발·보류 평가 |
| `design-run/stages/` | 최초 설계(자동 생성 시), 후보 설계, 진단, 평가 근거, 지침 제안, 두 Reviewer의 판정 |
| `design-run/inputs.json` | 브리프, 기존 부모 문서(지정 시), 실행 설정 |

## 기존 설계를 바꿀 때

```text
design/의 채택된 문서 세트를 이어받아 줘. 새 요구는 며칠 뒤 이전 알림이 재전달돼도 생성 이력이 늘지 않아야 한다는 거야. 영향을 받는 AC와 결정을 식별하고, ADR과 상세 설계의 기존 처리 절·검증 사례를 함께 갱신해 줘.
```

기존 문서 세트로 터미널에서 시작할 때는 실행 명령에 `--seed-docs design/`을 추가하고 새 출력 폴더를 지정하세요.

### 실제 개정 결과

공개 예제로 OpenCode에서 두 라운드를 실행했습니다. 첫 부모는 [기존 수령 알림 설계](examples/pickup/design_spec.md)입니다. [새 브리프](examples/pickup-cancellation/brief.md)는 예약을 취소하면 미발송 안내와 늦게 도착한 변경을 모두 차단하고, 다른 예약의 안내는 계속 보내도록 요구합니다.

첫 라운드에서 채택된 [ADR-001](examples/pickup-cancellation/adr.md)은 취소 상태와 미발송 안내 처리를 예약 단위로 묶었습니다. [상세 설계](examples/pickup-cancellation/design_spec.md)에도 취소와 지연 이벤트의 처리 순서가 반영됐습니다. 문서 평가에서 개발 사례는 2/4에서 4/4, 마지막 보류 사례는 0/1에서 1/1로 올랐습니다. 같은 실행에서 Reviewer 지침은 기존 3/4, 후보 2/4여서 두 번째 라운드가 기존 지침을 사용했습니다. [라운드별 판정과 근거](examples/pickup-cancellation/summary.json)

## 검증

저장소를 내려받았다면 Python 3.8 이상에서 다음 명령으로 예시의 문서 연결을 확인할 수 있습니다.

```bash
python3 skills/evolve-adr/scripts/check_decision.py examples/pickup --adr ADR-001 --ac AC-001 --ac AC-002
```

검사기는 AC가 요구사항과 해당 ADR 본문에 있고, 상세 설계가 그 ADR을 참조하는지 확인합니다. 상태 전환의 정확성은 실제 사례나 프로젝트 테스트로 검증합니다. 두 Reviewer를 비교하려면 비교할 부모, 바꿀 지침, 구현·평가 범위를 함께 지정하세요. [Reviewer 비교 지침](skills/evolve-adr/references/reviewer-comparison.md)
