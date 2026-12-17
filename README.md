# AI Radar

AI·개발 도구 소식을 매일 한국어 카드로 정리해 보여주는 정적 웹사이트와, 그 데이터를 만드는 파이프라인입니다. 외부 AI 에이전트가 밤사이 소식을 찾아 적어 두면, GitHub Actions가 원문을 다시 열어 확인한 뒤 GitHub Pages에 발행합니다.

**라이브 사이트: <https://zzmnxn.github.io/AI-Radar/>**

[핵심 특징](#핵심-특징) · [화면](#화면) · [운영 방식](#운영-방식) · [아키텍처](#아키텍처) · [에이전트 구조](#에이전트-구조) · [파일 구조](#파일-구조) · [로컬 실행과 개발](#로컬-실행과-개발) · [기여 규칙](#기여-규칙) · [License](#license)

## 핵심 특징

- **원문 확인**: 주장의 인용문이 원문에 있는지, 숫자가 맞는지, 뜻이 맞는지 차례로 확인합니다. 확인하지 않은 설명은 "원문 확인 안 됨"으로 구분해 보여줍니다.
- **AI 편집장**: 그날 카드 중 오늘 화면에 올릴 최대 5장을 고릅니다. AI가 쓴 이유에는 "AI 판단"을 붙입니다.
- **두 개의 레인**: 바로 알아야 할 것은 "오늘"에, 별이 늘어난 도구·반응 큰 글·제품별 변경은 "이번 주"에 모읍니다. 나머지는 "오늘 더 보기"에서 봅니다.
- **실패해도 유지**: 발행에 실패하면 직전 브리핑을 그대로 보여줍니다.
- **예산 상한**: 하루 비용과 모델 호출 수에 상한을 두고 장부에 기록합니다.
- **서버 없음**: 상태는 `data/`의 JSON 파일이고, 화면은 정적 사이트입니다.

## 화면

### 오늘

| 오늘 | 오늘 더 보기 |
|---|---|
| ![오늘 화면: 오늘의 핵심 카드 덱](docs/screenshots/today.jpg) | ![오늘 더 보기: 오늘 화면에 없는 소식 목록](docs/screenshots/today-more.jpg) |
| 핵심 카드를 한 장씩 넘겨 읽습니다. 아래에 조치 필요 항목과 그 밖의 소식이 이어집니다. | 오늘 화면에 없는 나머지 소식을 제목·출처로 훑어봅니다. |

### 이번 주

지난주(월~일) 소식을 모은 주간 호입니다.

| 급상승 도구 | 반응 큰 글 |
|---|---|
| ![급상승 도구: 별 증가량과 추이](docs/screenshots/week-rising.jpg) | ![반응 큰 글: Hacker News 점수순](docs/screenshots/week-discussed.jpg) |
| GitHub 별이 100개 이상 늘어난 도구를 증가량·현재 별 수와 함께 보여줍니다. | Hacker News 100점 이상 받은 글입니다. |

![제품별 변경: 도구마다 묶은 릴리스 변경](docs/screenshots/week-changes.jpg)

제품별 변경은 그 주의 릴리스·변경 기록을 도구별로 묶습니다.

해당하는 도구가 있는 주에는 급상승 도구 아래에 **다시 뜨는 도구** 구역이 나옵니다. 8주 안에 처음 소개한 도구 중 별이 다시 빠르게 늘어난 것을 처음 소개 날짜, 별 변화와 함께 보여줍니다.

### 찾아보기와 저장

| 찾아보기 | 저장 |
|---|---|
| ![찾아보기: 분야와 최신성 레이더, 점수순 목록](docs/screenshots/explore.jpg) | ![저장: 책갈피 카드](docs/screenshots/saved.jpg) |
| 분야 × 최신성 레이더와 검색·분류 필터. 최신순·오래된순·점수순으로 정렬합니다. | 저장한 기술은 그 브라우저에만 남습니다. |

### 기술 상세와 다크 모드

| 기술 상세 | 다크 모드 |
|---|---|
| ![기술 상세: 이해하기와 소개 이력](docs/screenshots/tech.jpg) | ![다크 모드의 오늘 화면](docs/screenshots/dark.jpg) |
| 요약, 소개 이력, 관련 기술, 근거와 원문을 모읍니다. | 처음에는 기기 설정을 따르고, 고른 테마를 기억합니다. |

### 모바일

<p>
  <img src="docs/screenshots/mobile-today.jpg" alt="모바일 오늘 화면" width="260">
  <img src="docs/screenshots/mobile-week.jpg" alt="모바일 이번 주 화면" width="260">
</p>

"이번 달" 메뉴는 아직 발행하지 않는다는 안내만 보여줍니다. 지난 날짜의 브리핑은 오늘 화면의 "지난 호 전체"에서 엽니다.

## 운영 방식

### 하루 시간표 (KST)

| 시각 | 하는 일 |
|---|---|
| 03~04시 | GPT·Claude 예약 실행이 슬롯 A·B·C로 소식을 찾아 Research DB에 적습니다. 지시문은 [prompts/research/](prompts/research/)에 있습니다. |
| 05:07 | GitHub Actions [Publish AI Radar](.github/workflows/daily.yml)가 발행합니다. |
| 06:37 | 보조 예약 실행. 이미 발행한 날이면 브리핑 생성을 건너뜁니다. |
| 07:00 | 화면 마감. 이때부터 화면은 오늘 브리핑을 기대하고, 없으면 "미발행" 배너와 직전 브리핑을 보여줍니다. |

GitHub 예약 실행은 늦을 수 있어 07:00을 넘기기도 합니다. 자정을 넘겨 05:00 전에 시작한 예약 실행은 수집 전이므로 아무것도 발행하지 않습니다. 수동 실행에는 이 제한이 없습니다.

### 검증과 편집

1. 발행일 전날 묶음과 GitHub 별 증가 저장소를 읽습니다.
2. 같은 소식을 하나의 사건으로 묶고, 믿기 어려운 출처만 있는 사건은 뺍니다.
3. 원문을 다시 가져와 인용 → 숫자 → 의미를 확인합니다.
4. 확인한 주장으로 한국어 카드를 만들고 등급(꼭 알아야 할 것·직접 써볼 것·지켜볼 것)을 매깁니다.
5. AI 편집장과 Editor가 오늘 화면을 구성합니다. 실패하면 자동 순서로 보여줍니다.
6. `validate-data`를 통과해야 `data/`를 커밋하고 Pages에 배포합니다.

### 이번 주 호

- 매 실행마다 지난 ISO 주의 호가 있는지 보고, 없으면 만듭니다. 월요일에 놓쳐도 그 주 안에 다시 시도합니다.
- 급상승 도구: 7일 별 증가 100 이상, 최대 5개.
- 다시 뜨는 도구: 호를 만드는 날 기준 56일(8주) 안, 대상 주보다 먼저 처음 소개한 도구 중 지난 7일 별 증가(환산)가 300 이상이면서 전주의 2배 이상, 최대 3개. AI 호출 없이 코드가 고르며, 급상승 후보·반응 큰 글에 오른 도구와 의심 지표가 붙은 도구는 뺍니다.
- 반응 큰 글: Hacker News 100점 이상, 최대 5개.
- 제품별 변경: 그 주의 릴리스·변경 기록·보안 권고를 도구별로 묶습니다. 최대 100묶음.
- 편집장 호출이 실패하면 숫자 순서로 발행합니다.

### Discord 알림

`DISCORD_WEBHOOK_URL`이 있을 때만, 배포에 성공한 뒤 보냅니다.

- **일간**: 새 데이터를 커밋했거나 재배포한 실행에서 카드 최대 5장과 사이트 링크.
- **주간**: 새 주간 호를 발행한 실행에서 급상승·다시 뜨는 도구·반응 큰 글·제품별 변경 요약과 링크.

### 예산과 실패

- 하루 비용 상한(`RADAR_DAILY_BUDGET_USD`)과 호출 상한(`RADAR_MAX_CALLS`)을 두고 `data/state/llm-budget.json`에 기록합니다. 운영 값은 $1.00 · 250회, 모델은 gpt-5.4-mini입니다.
- 리서치가 실패하면 직전 브리핑을 유지하고 화면에 실패 배너를 띄웁니다.
- 검증에 실패하면 커밋과 배포를 하지 않습니다.
- Editorial만 실패하면 Research 카드로 배포합니다.

### 저장소에 필요한 값

| 이름 | 종류 | 용도 |
|---|---|---|
| `OPENAI_API_KEY` | secret | 모델 호출 |
| `RESEARCH_DATABASE_URL` | secret | Research DB 읽기 |
| `RADAR_DATABASE_URL` | secret | 실행 사용량 기록 (선택) |
| `DISCORD_WEBHOOK_URL` | secret | Discord 알림 (선택) |
| `RADAR_MODEL` | variable | 모델 이름 |
| `RADAR_DAILY_BUDGET_USD`, `RADAR_MAX_CALLS` | variable | 예산과 호출 상한 |
| `RADAR_INPUT_USD_PER_MILLION`, `RADAR_OUTPUT_USD_PER_MILLION` | variable | 비용 추정 단가 |

Pages 소스는 GitHub Actions로 설정합니다. 워크플로를 수동 실행할 때는 `date`·`force`(다시 발행), `no_llm`(합성 데이터 점검), `deploy_only`(재배포), `rebuild_since`(과거부터 다시 발행), `weekly_trial`(주간 호 시험) 등을 고를 수 있습니다.

## 아키텍처

세부 원리(선별 점수, 검증 단계, 설정 값)는 [docs/how-it-works.html](docs/how-it-works.html)에 있습니다.

### 전체 구조

```mermaid
flowchart LR
    agents["GPT·Claude 예약 실행"] --> db[("Research DB")]
    subgraph actions["GitHub Actions"]
        pipeline["radar 파이프라인"] --> validate["validate-data"]
        deploy["웹 빌드 · Pages 배포"]
    end
    db -->|"읽기"| pipeline
    sources["원문 · GitHub"] --> pipeline
    model["OpenAI 모델"] <--> pipeline
    validate -->|"커밋"| data[("data/ JSON")]
    data --> deploy
    deploy --> pages["GitHub Pages"]
    pages --> reader["독자"]
    deploy -.->|"알림"| discord["Discord"]
```

웹은 `manifest.json`부터 읽고, manifest가 가리키며 해시가 맞는 파일만 사용합니다.

### 하루 흐름

```mermaid
flowchart TD
    start["예약 05:07 · 06:37"] --> gate{"05:00 KST 이후?"}
    gate -->|"아니오"| stop["발행 안 함"]
    gate -->|"예"| read["발견 읽기"]
    read --> cluster["사건 묶기"]
    cluster --> verify["게재 기준 · 원문 재검증"]
    verify --> card["카드 합성 · 등급 · 헤드라인"]
    card --> editorial["Editorial (편집장 · Editor)"]
    editorial --> weekly["주간 호 (필요할 때)"]
    weekly --> check{"validate-data 통과?"}
    check -->|"아니오"| keep["이전 사이트 유지"]
    check -->|"예"| deploy["커밋 · Pages 배포"]
    deploy --> notify["Discord 알림"]
```

리서치가 실패하거나 이미 발행한 날이어도 뒤 단계는 상태에 맞게 진행합니다. 실패한 리서치는 직전 브리핑을 덮어쓰지 않습니다.

### 주간 호 흐름

```mermaid
flowchart TD
    run["radar run --publish-lanes"] --> exists{"지난주 호가 있나?"}
    exists -->|"있음"| skip["건너뜀"]
    exists -->|"없음"| pick["지난주 카드에서 후보 고르기"]
    pick --> rising["급상승: 별 +100 이상"]
    pick --> talk["반응: HN 100점 이상"]
    pick --> changes["제품별 변경 묶기"]
    rising --> chief["AI 편집장 (실패하면 숫자 순서)"]
    talk --> chief
    changes --> chief
    chief --> file["editorial/weekly/YYYY-Www.json"]
    exists -->|"없음"| again["다시 뜨는 도구: 7일 +300 이상, 전주의 2배 이상 (코드, AI 없음)"]
    chief -.->|"이미 실은 도구 제외"| again
    again --> file
```

## 에이전트 구조

이 저장소에서 모델을 부르는 방식은 세 가지입니다.

| 구분 | 무엇 | 어디서 |
|---|---|---|
| **편집 에이전트** | OpenAI Agents SDK로 만든 에이전트 3개: 편집장(Curator), Editor, 주간 편집장 | [radar/editorial/sdk.py](radar/editorial/sdk.py) |
| 모델 호출 | 사건 묶기·개념 추출·의미 판정·카드 합성·헤드라인. SDK 없이 Responses API를 직접 부릅니다 | [radar/llm.py](radar/llm.py) |
| 발견 에이전트 | 소식을 찾아 DB에 적는 예약 실행(저장소 밖) | [prompts/research/](prompts/research/) |

### 편집 에이전트 (OpenAI Agents SDK)

확인이 끝난 카드 중에서 무엇을 어떻게 보여줄지 정하는 단계입니다. `openai-agents==0.26.2`를 `editorial` extra로 설치하고([pyproject.toml](pyproject.toml)), 버전이 다르면 실행하지 않습니다.

| 에이전트 | 입력 | 출력(스키마) | 부르는 곳 | 프롬프트 |
|---|---|---|---|---|
| 편집장 (Curator) | 오늘 후보 카드 | 등급·순위·선정 이유·조치 필요 (`ChiefDaily`) | [curate.py](radar/editorial/curate.py) | [curator.md](prompts/editorial/curator.md) |
| Editor | 고른 카드와 같은 기술의 관련 카드(최대 4장)의 확인된 주장 | 스토리 본문 (`EditorStories`) | [curate.py](radar/editorial/curate.py) | [editor.md](prompts/editorial/editor.md) |
| 주간 편집장 | 지난주 급상승·반응 큰 글·제품별 변경 후보 | 고른 항목·이유·제품별 요약 (`ChiefWeekly`) | [weekly.py](radar/editorial/weekly.py) | [chief-weekly.md](prompts/editorial/chief-weekly.md) |

세 에이전트 모두 `call_agent()` 하나를 거치며, 다음처럼 좁게 묶여 있습니다.

- **한 번에 한 턴, 도구 없음**: `Agent`에 지시문과 출력 스키마만 주고 `Runner.run(max_turns=1)`로 한 번 답을 받습니다. 에이전트가 웹을 열거나 다른 도구를 부르지 않습니다.
- **구조화 출력**: Pydantic 모델을 Structured Outputs 스키마로 보내고, 돌아온 답을 같은 모델로 다시 검증합니다.
- **기록 남기지 않음**: `store=False`, 트레이싱 끔, 자동 재시도 없음(`max_retries=0`), 시간 제한 60초.
- **입력 상한**: 입력이 1만 2천 토큰을 넘으면 부르지 않습니다. 그 전에 약한 후보부터 덜어내 맞춥니다(주간 호는 제품별 변경 상세 → 반응 큰 글 → 급상승 순).
- **예산 예약**: 부르기 전에 하루 예산·호출 수와 `editorial_caps`(하루 7회, 주간 3회)에서 몫을 먼저 잡고, 끝나면 실제 사용량으로 정산합니다.
- **실패 분류**: 거절·시간 초과·속도 제한·스키마 오류·API 오류로 나눠 기록하고, 원문이나 응답 본문은 실행 기록에 넣지 않습니다.

에이전트의 답은 그대로 발행되지 않습니다. 코드가 다시 확인합니다.

- 스토리가 인용한 주장 ID가 원래 카드에서 **확인된(supported) 주장**인지, 카드 ID가 넘겨준 범위 안에 있는지 봅니다.
- 비교 스토리는 이전 카드와 새 카드의 짝이 맞는지 봅니다.
- 주간 호의 "써 보기" 명령은 카드 주장에 실제로 있는 문구일 때만 남깁니다.
- 걸린 스토리는 빼고 다음 후보로 한 번 채웁니다. 편집장이 실패하면 점수 순 자동 편집본을 유지합니다.
- 진행 상황을 체크포인트로 저장해, 다시 실행하면 이미 받은 답은 재사용합니다.

```mermaid
sequenceDiagram
    participant W as daily.yml
    participant C as curate.py
    participant S as sdk.call_agent
    participant M as OpenAI 모델
    W->>C: run --publish-agent-feed
    C->>S: Curator(오늘 후보)
    S->>S: 입력 상한·예산 예약
    S->>M: Runner.run (1턴, 도구 없음)
    M-->>S: ChiefDaily JSON
    S-->>C: 스키마 검증된 답
    loop 상위 후보마다
        C->>S: Editor(카드 + 확인된 주장)
        S->>M: Runner.run
        M-->>S: EditorStories JSON
        S-->>C: 답
        C->>C: 주장 ID·카드 ID 다시 확인
    end
    C->>W: 편집본 발행 (실패 시 자동 편집본 유지)
```

로컬에서는 공개 데이터를 건드리지 않고 시험할 수 있습니다: `python -m radar run --editorial-shadow`는 `out/editorial-shadow/`에만 결과를 씁니다.

### 발견 에이전트

GPT와 Claude 예약 실행 2개가 각각 슬롯 A·B·C를 돌아 하루 6번 실행합니다. 지시문 기준 실행 시각은 03~04시 KST이며, 발견을 Research DB의 `radar_research_landing`에 적습니다. 예약 등록과 에이전트가 쓰는 모델은 저장소 밖에서 설정합니다.

| 슬롯 | 맡는 범위 | 지시문 |
|---|---|---|
| A | AI 제품·코딩 에이전트·공식 변화 | [slot-a.md](prompts/research/slot-a.md) |
| B | 커뮤니티 실사용·자동화 워크플로 | [slot-b.md](prompts/research/slot-b.md) |
| C | 신흥 기술·오픈소스·개발 생태계 | [slot-c.md](prompts/research/slot-c.md) |

여기에 파이프라인의 코드([radar/discover/github.py](radar/discover/github.py), 모델 호출 없음)가 별이 늘어난 GitHub 저장소를 후보 D로 더합니다.

### 역할 사이의 흐름

```mermaid
flowchart TD
    gpt["GPT 예약 실행 (A·B·C)"] --> landing[("radar_research_landing")]
    claude["Claude 예약 실행 (A·B·C)"] --> landing
    landing -->|"발견"| cluster["사건 묶기"]
    code["GitHub 발견 (코드)"] -->|"후보 D"| cluster
    cluster -->|"사건의 첫 제목"| concepts["개념 추출"]
    cluster -->|"사건의 주장과 원문 근거"| judge["의미 판정"]
    judge -->|"확인된 주장 + 조사 메모"| synth["카드 합성"]
    synth -->|"카드 제목"| headline["헤드라인"]
    synth -->|"Today 후보"| chief["편집장 (Curator)"]
    chief -->|"순위·선정 이유"| editor["Editor"]
    editor --> today["오늘 편집본"]
    synth -->|"지난주 카드"| weekly["주간 편집장"]
    weekly --> week["주간 호"]
    synth -->|"소개한 도구 + 별 기록"| resurging["다시 뜨는 도구 선정 (코드)"]
    resurging --> week
```

### 파이프라인의 모델 역할

| 역할 | 입력 → 출력 | 호출 | 실패하면 |
|---|---|---|---|
| 사건 묶기 | 발견 목록·최근 사건 → 사건 그룹 | 실행당 1회 | URL 규칙으로 묶은 그룹 사용 |
| 개념 추출 | 사건 제목 → 개념 이름 | 제목 300개씩 최대 5회 | 그 묶음의 개념 없음 |
| 의미 판정 | 주장과 원문 근거 → 판정 | 주장 10개씩, 실패하면 1회 재시도 | 판정 안 된 주장 때문에 사건이 탈락할 수 있음 |
| 카드 합성 | 확인된 주장·조사 메모 → 한국어 카드 | 사건당 1회, 형식 오류면 1회 재시도 | 그 카드는 빠짐 |
| 헤드라인 | 선별된 카드 제목 → 30자 이내 요약 | 실행당 1회 | "오늘의 AI 브리핑" |
| 편집장 (Curator) | Today 후보 → 등급·순위·선정 이유·조치 문구 | 1회 | 점수 순 자동 편집본 |
| Editor | 상위 후보의 확인된 주장 → 스토리 | 1회, 빠진 만큼 다음 후보 1회 | 그 스토리 제외, 일시 오류면 자동 편집본 유지 |
| 주간 편집장 | 지난주 후보 → 급상승·반응·제품별 요약 | 주간 호당 1회 | 숫자 순서, 요약 없음 |

- **모델**: 모든 역할이 `RADAR_MODEL`(운영 값 gpt-5.4-mini)을 씁니다. 편집장과 Editor는 `config/pipeline.yaml`의 `models`로 바꿀 수 있고 지금은 비어 있습니다.
- **전체 상한**: 하루 비용 `RADAR_DAILY_BUDGET_USD`, 호출 수 `RADAR_MAX_CALLS`(없으면 101). 상한에 걸려 사건을 처리하지 못하면 남은 사건은 건너뜁니다.
- **편집 상한**: 편집장과 Editor는 합쳐 하루 7회, 주간 편집장은 ISO 주 3회(`editorial_caps`).
- **입출력 상한(토큰)**: 사건 묶기 입력 6만·출력 4,000, 카드 합성 입력 6만·출력 5,000, 편집 역할 입력 1만 2천, 편집장 출력 4,000, Editor 출력 1,600.

주간 호의 "다시 뜨는 도구"는 모델 역할이 아닙니다. [radar/editorial/weekly.py](radar/editorial/weekly.py)의 `resurging`이 저장된 카드와 별 스냅샷만으로 고르므로 프롬프트와 호출이 없습니다.

### 프롬프트와 설정 위치

| 역할 | 프롬프트 | 설정 |
|---|---|---|
| 발견 에이전트 | [prompts/research/](prompts/research/) | 일정은 저장소 밖에서 설정 |
| 사건 묶기 | [cluster.md](prompts/cluster.md) | Actions 변수 `RADAR_*` |
| 개념 추출 | [concepts.md](prompts/concepts.md) | Actions 변수 `RADAR_*` |
| 의미 판정 | [judge.md](prompts/judge.md) | `config/pipeline.yaml`의 `research` (원문 fetch 상한) |
| 카드 합성 | [synthesize.md](prompts/synthesize.md) | `config/pipeline.yaml`의 `research` (선별 점수) |
| 헤드라인 | [headline.md](prompts/headline.md) | Actions 변수 `RADAR_*` |
| 편집장 (Curator) | [curator.md](prompts/editorial/curator.md) | `config/pipeline.yaml`의 `models.chief`, `editorial_caps`, `lanes` |
| Editor | [editor.md](prompts/editorial/editor.md) | `config/pipeline.yaml`의 `models.editor`, `editorial_caps` |
| 주간 편집장 | [chief-weekly.md](prompts/editorial/chief-weekly.md) | `config/pipeline.yaml`의 `models.chief`, `editorial_caps`, `lanes` |
| GitHub 발견 (코드) | 없음 | `config/pipeline.yaml`의 `discovery.github` |

## 파일 구조

```
radar/                     파이프라인 (Python)
  __main__.py              CLI 진입점
  research.py              Research DB 읽기와 행 검증
  research_slice.py        하루 실행 (run_research)
  research_events.py       사건 묶기
  research_gate.py         게재 기준
  research_verify.py       근거 재검증
  research_cards.py        카드 합성
  research_select.py       선별과 등급
  research_trends.py       떠오르는 개념
  discover/github.py       GitHub 저장소 발견과 별 스냅샷
  editorial/               기술 식별·이력, Today 편집(curate), 주간 호(weekly)
  discord.py               일간·주간 알림
  publish.py               스테이징 → manifest 교체, 실패 시 복구
  llm.py                   모델 호출과 예산 장부
  models.py                데이터 형식의 정본
  migrations/              관측 DB 테이블
config/
  pipeline.yaml            선별 점수, 출처 목록, 레인, GitHub 발견 설정
  merge_overrides.yaml     기술 병합 예외
prompts/
  research/                예약 실행용 지시문 (slot-a·b·c)
  editorial/               편집장·Editor 지시문
  *.md                     사건 묶기·판정·합성·헤드라인·개념
schemas/                   공개 JSON의 스키마 (모델에서 생성)
web/src/                   React + Vite 화면
  main.tsx                 메뉴, 테마, 오늘 화면
  today-stories.tsx        핵심 카드 덱
  week-page.tsx            이번 주
  explore-page.tsx         찾아보기 (레이더: explore-radar.tsx)
  saved-page.tsx           저장
  tech-page.tsx            기술 상세
  archive-page.tsx         지난 호
  lib/                     데이터 읽기·정렬 로직과 테스트
data/                      발행 결과
  briefings/  index/       날짜별 브리핑과 연도 색인
  editorial/               오늘 편집본, 기술 상세, 주간 호
  state/  runs/            검증 기록, 별 스냅샷, 예산 장부, 실행 이력
  manifest.json            공개 파일 목록과 해시
docs/                      how-it-works.html, screenshots/, diagrams/
tests/                     오프라인 테스트와 고정 데이터
.github/
  workflows/               daily.yml (발행·배포), ci.yml (테스트)
  scripts/                 데이터 커밋, 과거 날짜 다시 생성
```

## 로컬 실행과 개발

Python 3.12 이상, Node 24 이상, [uv](https://docs.astral.sh/uv/)가 필요합니다.

### 설치

```sh
uv sync --extra editorial --extra postgres
source .venv/bin/activate
npm --prefix web ci
```

### 키 없이 미리보기

`--no-llm`은 합성 데이터로 전체 흐름을 돌립니다. `data/`가 아닌 `--data` 폴더를 지정해야 합니다.

```sh
python -m radar run --no-llm --data .preview-data
python -m radar validate-data --strict --data .preview-data
RADAR_DATA="$PWD/.preview-data" npm --prefix web run dev
```

`RADAR_DATA`를 빼면 저장소의 `data/`를 보여줍니다.

```sh
npm --prefix web run dev      # 개발 서버
npm --prefix web run build    # 타입 검사 + web/dist 빌드
```

### 테스트

```sh
python -m pytest -q
uvx ruff@0.15.0 check radar tests
uvx ruff@0.15.0 format --check radar tests
npm --prefix web test
```

### 주요 CLI 명령

`python -m radar <명령> --help`로 전체 옵션을 볼 수 있습니다. `run`의 실제 발행에는 위 표의 값이 환경 변수로 필요합니다. 관측 DB 주소의 환경 변수 이름은 `DATABASE_URL`입니다.

| 명령 | 하는 일 |
|---|---|
| `run` | 오늘(KST) 브리핑 발행 |
| `run --publish-agent-feed` | AI 편집본을 오늘 화면에 발행 |
| `run --publish-lanes` | 때가 된 주간 호 발행 |
| `run --editorial-shadow` | 발행하지 않고 편집 결과만 `out/`에 쓰기 |
| `validate-data [--strict]` | 발행 데이터 검증. `--strict`는 Editorial 오류도 실패 처리 |
| `notify-discord --dry-run` | 보낼 내용만 출력 (`--week YYYY-Www`로 주간 호) |
| `rewind --since YYYY-MM-DD` | 그 날짜부터의 발행물 삭제 (다시 만들기 전 단계) |
| `export-schema` | JSON 스키마 생성 |
| `ingest-db migrate` | 관측 DB의 없는 테이블 생성 |

## 기여 규칙

`radar/`, `config/`, `prompts/`, `web/src/`, `.github/workflows/`, `schemas/`의 동작·기준·설정·프롬프트를 바꾸면 **같은 커밋에서** [docs/how-it-works.html](docs/how-it-works.html)의 해당 섹션도 고칩니다. 테스트만 바꾸거나 동작이 그대로인 리팩터링은 예외입니다. 전체 규칙은 [AGENTS.md](AGENTS.md), 화면 디자인 규칙은 [DESIGN.md](DESIGN.md)를 봅니다.

## License

[MIT](LICENSE) © 2026 Jimin Park
