# AI Radar

AI 기술 소식을 매일 한국어 카드로 정리해 보여주는 정적 웹사이트와, 그 데이터를 만드는 파이프라인입니다. 모든 문장은 원문 인용으로 다시 확인한 것만 게시하고, 확인하지 못한 내용은 "원문 확인 안 됨"으로 구분해 보여줍니다.

> 작동 원리의 세부(선별 점수, 검증 단계, 설정 값)는 [docs/how-it-works.html](docs/how-it-works.html)에 있습니다. 기능을 바꾸면 이 문서도 함께 고칩니다([AGENTS.md](AGENTS.md)).

## 무엇을 하나

1. **발견**: GPT·Claude 예약 실행이 밤사이 AI 소식을 찾아 Research DB에 적습니다.
2. **검증**: 매일 아침 `radar run`이 같은 소식을 하나의 사건으로 묶고, 원문을 다시 열어 인용·숫자·의미를 확인합니다.
3. **편집**: 확인된 내용만으로 한국어 카드를 만들고 등급(꼭 알아야 할 것·직접 써볼 것·지켜볼 것)을 매깁니다. 편집 단계(Curator·Editor)가 Today에 올릴 이야기·대화·비교 스토리를 씁니다.
4. **발행**: 결과를 `data/` 아래 JSON으로 저장하고, 검증을 통과하면 커밋한 뒤 GitHub Pages에 배포합니다.
5. **화면**: 독자는 Today(오늘의 스토리), Explore(기술 검색), Saved(저장한 기술), 날짜별 브리핑을 봅니다.

## 아키텍처

![아키텍처](docs/diagrams/architecture.png)

- 파이프라인은 DB에서 **읽기만** 하고 결과를 파일로 저장합니다. 상태의 정본은 `data/`의 JSON이며, 일관성은 Git 커밋 단위로 지킵니다.
- 웹은 `manifest.json`부터 읽고, manifest가 가리키고 해시가 맞는 파일만 사용합니다.
- 실패해도 직전 브리핑을 유지합니다. 검증이 통과하지 않으면 커밋과 배포를 하지 않습니다.

### 하루 흐름 (`radar run`)

![하루 흐름](docs/diagrams/daily-flow.png)

| 단계 | 하는 일 | 모델 호출 |
|---|---|---|
| 읽기 | 발행일 전날 묶음(2 에이전트 × 슬롯 A·B·C = 6개 실행)을 읽는다. 형식이 틀린 행은 사유와 함께 거부한다 | 없음 |
| 사건 묶기 | URL 규칙으로 후보군을 만들고 모델이 최종 그룹과 새 정보 여부를 판정한다 | 1회 |
| 근거 재검증 | 원문을 가져와 인용 존재 → 숫자 일치 → 의미 판정 순으로 확인한다 | judge |
| 카드 합성 | 검증된 주장만으로 한국어 카드와 GenUI 블록을 만든다 | 사건당 1회 |
| 선별·등급 | 취향 적합도·중요도·합의·공식 확인으로 점수를 매기고 등급을 나눈다 | 없음 |
| 헤드라인 | 30자 이내로 그날의 흐름을 요약한다 | 1회 |
| 발행 | 스테이징에서 스키마를 검증한 뒤 manifest를 마지막에 교체한다 | 없음 |
| Editorial | Curator가 후보를 고르고 Editor가 스토리를 쓴다. 실패하면 Research만으로 배포한다 | 하루 최대 7회 |

## 저장소 구조

```
radar/            파이프라인 (Python)
  research.py       Research DB 읽기와 행 검증
  research_*.py     사건 묶기 · 재검증 · 카드 합성 · 선별 · 트렌드
  research_slice.py 하루 실행 진입점 (run_research)
  editorial/        기술 식별·이력, Editorial 발행, Curator·Editor
  publish.py        스테이징 → manifest 교체, 실패 시 복구
  llm.py            모델 호출과 일 예산 장부
config/           선별 점수, 분류, 병합 예외 설정
prompts/          모델 프롬프트 (research/ 예약 실행용, editorial/ 편집용)
schemas/          공개 JSON 파일의 스키마 (모델에서 생성)
data/             발행 결과: briefings/ · editorial/ · index/ · state/ · manifest.json
web/              React + Vite 정적 사이트 (Today · Explore · Saved · 브리핑)
docs/             how-it-works.html, diagrams/
.github/          daily.yml(예약 발행·배포), ci.yml(테스트)
tests/            오프라인 테스트와 고정 데이터
```

## 로컬 미리보기

Python 3.12 이상과 Node 24 이상이 필요합니다. 키 없이 합성 데이터로 전체 화면을 확인할 수 있습니다.

```sh
python -m pip install ".[dev]"
python -m radar run --no-llm --data .preview-data
python -m radar validate-data --strict --data .preview-data
npm --prefix web ci
RADAR_DATA="$PWD/.preview-data" npm --prefix web run dev
```

테스트는 `python -m pytest`와 `npm --prefix web test`로 실행합니다.

## 실제 발행

필요한 값은 아래와 같습니다. 요금은 설정한 단가로 KST 날짜별 추정액을 계산하며 호출 수·토큰은 `data/state/llm-budget.json`에 기록합니다.

| 값 | 용도 |
|---|---|
| `OPENAI_API_KEY`, `RADAR_MODEL` | 모델 호출 |
| `RADAR_DAILY_BUDGET_USD`, `RADAR_MAX_CALLS` | 일 예산과 호출 상한 (운영 $1.00 · 250회) |
| `RADAR_INPUT_USD_PER_MILLION`, `RADAR_OUTPUT_USD_PER_MILLION` | 비용 추정 단가 |
| `RESEARCH_DATABASE_URL` | Research DB 읽기 전용 연결 |
| `DATABASE_URL` | 실행 사용량 기록 (선택) |

```sh
python -m radar run                      # 오늘(KST) 브리핑 발행
python -m radar run --publish-agent-feed # 검증된 AI 편집본을 Today에 발행
python -m radar validate-data --strict   # Research와 Editorial 검증
```

GitHub에서는 API 키와 DB 주소를 Actions secret, 나머지를 Actions variables로 등록하고 Pages 소스를 GitHub Actions로 선택합니다. 기본 브랜치에서 **Publish AI Radar**를 수동 실행할 수 있습니다.

### 발행 운영

- 예약 실행은 한국 시각 05:07과 06:37입니다. 03~04시 수집이 끝난 뒤에 돕니다. GitHub 예약이 늦으면 화면 마감(07:00)을 넘길 수 있습니다. 이미 발행된 날의 보조 실행은 건너뜁니다. 자정을 넘겨 05:00 전에 시작된 예약 실행은 수집 전이므로 발행하지 않습니다.
- 입력: `date`·`force`(같은 날 재발행), `no_llm`(러너 안에서 합성 데이터만 검증, 반영 안 됨), `deploy_only`(생성 없이 마지막 스냅샷 재배포), `fail_stage`(실패 복구 드릴), `rebuild_since`(과거부터 다시 발행), `max_calls`·`budget_usd`(그 실행에만 적용).
- 실행 요약에서 Generation, Validation, Commit, Deployment를 각각 확인합니다. 상세 로그는 Actions artifact(`out/run-log.json`)에 30일 보관합니다.
- 발행 도중 종료되면 다음 `run` 또는 `validate-data`가 마지막 커밋 상태로 복구합니다.

### Editorial 검증과 복구

`validate-data`는 Research와 Editorial 상태를 각각 출력합니다. `editorial: not_published`는 편집본이 아직 없는 상태, `invalid`는 오류에 표시된 파일과 원본 해시를 확인할 상태입니다. 같은 날짜로 일반 발행을 다시 실행하면 Research를 유지한 채 Editorial만 다시 만듭니다. 손상된 편집본은 배포에서 제외하고 Today는 원본 Research 카드를 보여줍니다.

격리된 디렉터리에서 실패와 복구를 재현할 수 있습니다. 첫 실행 후 Research는 정상, Editorial은 미발행이어야 하고 재실행 후에는 둘 다 정상이며 Research manifest 해시는 같아야 합니다.

```sh
preview_dir="$(mktemp -d)"
RADAR_FAIL_STAGE=editorial python -m radar run --no-llm --data "$preview_dir"
python -m radar validate-data --data "$preview_dir"
shasum -a 256 "$preview_dir/manifest.json"
python -m radar run --no-llm --data "$preview_dir"
python -m radar validate-data --strict --data "$preview_dir"
shasum -a 256 "$preview_dir/manifest.json"
```

유료 비교 실행은 `uv sync --extra editorial` 후 `python -m radar run --editorial-shadow --date YYYY-MM-DD`로 합니다. 결과는 `out/editorial-shadow/`에 쓰이며 공개 데이터에는 들어가지 않습니다.

### 과거 날짜 다시 만들기

`python -m radar rewind --since YYYY-MM-DD`는 그 날짜부터의 발행물을 지우고 manifest를 직전 발행일로 되돌립니다. Actions의 `rebuild_since` 입력은 되돌린 뒤 오늘까지 차례로 발행하고, 하루라도 실패하면 `data/`를 원래대로 복구합니다.
