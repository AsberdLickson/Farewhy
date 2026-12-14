# 언제살래 데이터 파이프라인

이 문서는 언제살래(FareWhy)가 데이터를 **언제, 어디서, 어떤 항목으로** 받아 **어떤 형태로 저장**하고, **실패하면 어떻게 되는지**를 한 장으로 정리한 것입니다. 내용은 코드(`collect.py`, `explain.py`, `.github/workflows/collect.yml`, `schema*.sql`)와 같게 유지합니다.

## 1. 전체 흐름

```mermaid
flowchart LR
    subgraph 매일 자동 수집 [GitHub Actions · 하루 2회]
        A1[SerpApi<br/>구글 항공권] --> C[collect.py]
        A2[Travelpayouts<br/>편도 캐시가] --> C
        A3[수출입은행<br/>환율] --> C
        C --> E[explain.py<br/>Gemini 설명 + 검증]
    end
    C --> DB[(Supabase)]
    E --> DB
    O1[공휴일 · 기후<br/>한 번 적재] --> DB
    O2[유류할증료<br/>월 1회 직접 입력] --> I[insights.py]
    DB --> J[analyze.py<br/>판단 · 적중 기록]
    J --> APP[Streamlit 대시보드]
    I --> APP
```

## 2. 언제 실행되나

| 예약 (한국 시간) | 모드 | 하는 일 |
| --- | --- | --- |
| 매일 09:23 | full | Travelpayouts + SerpApi(노선 6회) + 환율(최근 3일), 이어서 AI 설명 |
| 매일 21:23 | light | Travelpayouts만, 이어서 AI 설명(근거가 같으면 다시 만들지 않음) |
| Actions 탭 수동 실행 | auto | 한국 시간 12시 이후면 full, 이전이면 light |

- 정각은 GitHub가 붐벼 늦어지므로 23분에 예약합니다. 실제 실행은 몇 분~몇 시간 늦을 수 있어, 모드는 시계가 아니라 **어느 예약인지**로 정합니다.
- 처음에는 전체 수집을 밤(21:23)에 했으나 밤 예약이 자주 밀리거나 빠져서 아침(09:23)으로 옮겼습니다([날짜 확인]).

## 3. 어디서, 어떤 항목을 받나

| 소스 | 받는 항목 | 조건 | 저장 테이블 | 용도 |
| --- | --- | --- | --- | --- |
| SerpApi (구글 항공권) | 왕복 최저가, 가격 수준(low/typical/high), 평소 가격대, 최근 약 60일 가격 이력 | 인천 출발 6개 노선, 왕복 2026-12-26~12-30, 성인 1명·일반석·경유 포함·수하물 미지정, KRW | `price_insights`, `price_history` | 판단의 기준 |
| Travelpayouts | 편도 캐시가, 항공사, 편명, 경유 횟수, 판매처 | 6개 노선, 12월~2월 출발, 노선·월마다 30건 | `prices` | 대안 출발일 참고 (판단에는 안 씀) |
| 한국수출입은행 | 매매기준율 | JPY(100), THB, USD | `fx_rates` | 현지 경비 참고 |
| 공공데이터포털 특일 정보 | 공휴일 날짜와 이름 | 2026~2027년, 한 번 적재 (`load_holidays.py`) | `holidays` | 연휴 표시 |
| Open-Meteo | 2016~2025년 일별 기온·강수 → 월 평년값 | 6개 여행지 + 서울, 한 번 적재 (`load_climate.py`) | `climate.json` 파일 | 여행지 정보 |
| 대한항공 공지 | 월별 유류할증료 | 사람이 매월 확인해 `insights.py`에 입력 | 코드 상수 | 가격 변화 요인 점검 |
| Gemini (`gemini-flash-latest` → `gemini-flash-lite-latest`) | 노선별 '왜' 설명 문장 | 코드가 계산한 근거만 입력, 숫자·판단·형식 검증 후 저장 | `reports` | 화면의 '왜' 설명, 판단 적중 기록 |

SerpApi 무료 한도는 월 250회이고, 정기 수집이 6노선 × 30일 = 180회를 씁니다. 일정을 하나 더 늘리면 360회로 한도를 넘기 때문에 노선마다 일정 하나만 조회합니다.

## 4. 어떤 형태로 저장하나 (Supabase)

| 테이블 | 쌓는 방식 | 키 | 주요 칼럼 |
| --- | --- | --- | --- |
| `price_insights` | 실행마다 추가 | id | collected_at, route, outbound_date, return_date, lowest_price, price_level, typical_low, typical_high |
| `price_history` | 덮어쓰기 | route + outbound_date + return_date + date | price (그날의 구글 가격, 한국 날짜 기준) |
| `prices` | 실행마다 추가 | id | collected_at, route, departure_at, airline, flight_number, price(편도), transfers, gate |
| `fx_rates` | 덮어쓰기 | date + currency | rate |
| `holidays` | 덮어쓰기 | date | name, is_holiday |
| `reports` | 덮어쓰기 (노선마다 하루 1건) | route + day | verdict, confidence, facts(AI에 준 근거 원본), facts_hash, headline, points, caution, source(gemini/template), model, validated, bad_numbers, raw(AI 원문) |
| `collect_runs` | 실행마다 추가 | id | started_at, mode, trigger, source, status(성공/실패/경고), rows, seconds, error |

- 모든 테이블은 행 단위 보안(RLS)을 켜서 공개 키로는 읽거나 쓸 수 없고, 수집 스크립트와 대시보드만 비밀 키로 접근합니다.
- API 키는 GitHub Secrets와 Streamlit Secrets에만 두고 저장소에는 올리지 않습니다(`.gitignore`에 `.env`).
- `reports`에는 AI에 준 근거와 AI 원문을 검증 실패 여부와 함께 그대로 남겨, 나중에 설명이 맞았는지 다시 볼 수 있습니다.

## 5. 실패하면 어떻게 되나

### 알아차리기

1. **소스별 실패**: 한 소스가 실패해도 나머지는 계속 받고, 끝에 빨간불(exit 1)로 끝납니다. GitHub는 실패한 Actions를 저장소 주인에게 메일로 알립니다.
2. **일시적 오류**: 네트워크 오류나 서버 오류(5xx)는 30초 뒤 한 번 더 시도합니다. 키 오류·한도 초과(4xx)는 다시 해도 같으므로 바로 실패로 기록합니다.
3. **예약 자체가 빠진 경우**: 빨간불도 켜지지 않으므로, 매 실행 시작 때 마지막 구글 인사이트 수집이 30시간 넘게 지났는지 확인해 '경고'로 남기고 빨간불로 끝냅니다.
4. **기록**: 실행마다 소스별 결과를 `collect_runs`에 남기고, 대시보드의 '수집 운영 기록'에서 최근 30일 성공률과 실패·경고 건수를 보여줍니다.
5. **화면 표시**: 대시보드 첫 화면에 마지막 가격 수집 시각을 표시하고, 36시간이 넘으면 '데이터 지연'으로 바뀝니다. 구글 인사이트가 2일 이상 끊기면 판단 신뢰도가 '낮음'으로 내려갑니다.

### 메우기

| 데이터 | 하루 빠지면 | 복구 |
| --- | --- | --- |
| 구글 가격 이력 (`price_history`) | 다음 성공 때 자동으로 채워짐 | 매번 약 60일치를 받아 덮어쓰므로 할 일 없음 |
| 구글 가격 수준·그날 최저가 (`price_insights`) | 그날 값은 비어 있음 | 다시 받을 수 없으므로 빈 날로 두고 신뢰도에 반영 |
| 편도 캐시가 (`prices`) | 그날 값은 비어 있음 | 판단에 쓰지 않으므로 영향 없음 |
| 환율 (`fx_rates`) | 2일 이내면 자동으로 채워짐 | 매번 최근 3일치를 다시 받음 |
| AI 설명 (`reports`) | 다음 실행 때 다시 만듦 | 수집이 실패해도 항상 실행되고, AI가 실패하면 기본 설명 저장 |

### 수동 복구 절차

1. GitHub 저장소 → Actions → collect → **Run workflow**로 다시 실행합니다.
2. 한국 시간 12시 이후에 누르면 full 모드라 SerpApi를 6회 씁니다. 한도 여유는 월 70회 정도이므로 한 달에 11번까지만 수동으로 돌릴 수 있습니다.
3. 실행 후 `py status.py`로 공백이 메워졌는지 확인합니다.

## 6. 점검 도구

| 명령 | 하는 일 |
| --- | --- |
| `py status.py` | 판단 기록 기간·건수, 판단 적중 기록, 날짜별 수집 공백 (읽기 전용) |
| `py check.py` | 가격 이상치, 중복, 누락 검수 (읽기 전용) |
| `py export_summary.py` | 화면 수치를 같은 코드로 뽑아 CSV로 저장 (문서와 화면 대조용) |
| `py explain.py --dry-run` | AI 설명을 만들어 보기만 하고 저장하지 않음 |

## 7. 운영 기록

| 날짜 | 일 | 대응 |
| --- | --- | --- |
| [수집 시작일] | 수집 시작 | — |
| [날짜 확인] | 밤 예약(21:23)이 자주 밀리거나 빠짐 | 전체 수집을 아침 예약(09:23)으로 이동 |
| [날짜 확인] | Gemini 503·시간 초과 | 재시도 후 Flash-Lite로, 그래도 실패하면 기본 설명 |
| 2026-12-15 | 수집 감시 추가 | 수집 기록 테이블, 재시도, 예약 누락 경고, 화면 최신성 표시 |
| [status.py 결과] | 수집 공백 [N]일 | [공백 날짜와 원인] |
