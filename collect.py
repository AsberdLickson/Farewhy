"""가격·인사이트·환율 수집 스크립트.

사용법
    py collect.py               # 자동: 한국 시간 12시 이후면 전체, 이전이면 가볍게
    py collect.py --mode light  # Travelpayouts 가격만 (SerpApi 횟수 안 씀)
    py collect.py --mode full   # 전체 (SerpApi 6회 사용)

GitHub Actions는 하루 2번(한국 09:23·21:23 예약) 실행하고, 어느 예약인지로 모드를 정합니다.
실제 실행은 몇 시간 늦어질 수 있어서 시계가 아니라 예약 이름으로 구분합니다.
  09:23 예약 → full : Travelpayouts + SerpApi 인사이트·가격 이력 + 환율(최근 3일)
  21:23 예약 → light: Travelpayouts 가격만
  (처음에는 반대였으나, 밤 예약이 자주 밀리거나 빠져서 전체 수집을 아침으로 옮김. collect.yml 참고)

수집 감시 (PIPELINE.md 참고)
  - 소스마다 따로 실행하고, 한 소스가 실패해도 나머지는 계속 받습니다.
  - 요청이 네트워크 오류나 서버 오류(5xx)로 실패하면 30초 뒤 한 번 더 시도합니다.
  - 실행 결과(소스별 성공·실패, 저장 행 수, 오류)를 collect_runs 테이블에 남깁니다.
  - 마지막 구글 인사이트 수집이 36시간 넘게 지났으면 '예약 누락'으로 보고 경고합니다.
  - 실패나 경고가 있으면 마지막에 빨간불(exit 1)로 끝나 GitHub가 메일로 알립니다.
"""
import argparse
import os
import sys
import time
from datetime import datetime, timedelta, timezone

import requests

from db import env, insert, load_env, upsert

KST = timezone(timedelta(hours=9))

# 노선 설정 ------------------------------------------------------------------
# tp    : Travelpayouts 도착 코드 (도시 코드라 여러 공항 포함)
# serp  : SerpApi 도착 공항 (왕복 인사이트가 나오는 것을 확인한 공항)
# fx    : 설명에 쓸 통화 (동·대만달러는 수출입은행에 없어 USD로 대체)
ROUTES = [
    {"route": "ICN-TYO", "tp": "TYO", "serp": "NRT", "fx": "JPY(100)"},
    {"route": "ICN-OSA", "tp": "OSA", "serp": "KIX", "fx": "JPY(100)"},
    {"route": "ICN-FUK", "tp": "FUK", "serp": "FUK", "fx": "JPY(100)"},
    {"route": "ICN-TPE", "tp": "TPE", "serp": "TPE", "fx": "USD"},
    {"route": "ICN-BKK", "tp": "BKK", "serp": "BKK", "fx": "THB"},
    {"route": "ICN-DAD", "tp": "DAD", "serp": "DAD", "fx": "USD"},
]

# Travelpayouts에서 조회할 출발 월
TP_MONTHS = ["2026-12", "2027-01", "2027-02"]

# SerpApi는 노선마다 이 왕복 일정 하나를 매일 같은 조건으로 조회합니다.
# 조건이 매일 같아야 인사이트를 날짜별로 비교할 수 있으니 중간에 바꾸지 마세요.
SERP_OUTBOUND = "2026-12-26"
SERP_RETURN = "2026-12-30"

FX_KEEP = {"JPY(100)", "THB", "USD"}

RETRY_WAIT = 30          # 요청 실패 시 다시 시도하기 전 기다리는 시간(초)
MISSED_HOURS = 36        # 마지막 인사이트 수집이 이보다 오래되면 예약 누락으로 봄
                         # (GitHub 예약은 3~15시간 늦게 도는 일이 잦아 전체 수집 간격이 27시간까지 벌어진 적이 있음)


def get_retry(url, **kwargs):
    """GET 요청. 네트워크 오류나 5xx면 RETRY_WAIT초 뒤 한 번만 다시 시도합니다.
    4xx(키 오류·한도 초과 등)는 다시 해도 같으므로 바로 실패로 넘깁니다."""
    try:
        resp = requests.get(url, **kwargs)
        if resp.status_code < 500:
            return resp
        reason = f"서버 오류 {resp.status_code}"
    except requests.RequestException as e:
        reason = f"네트워크 오류 {type(e).__name__}"
    print(f"    ↻ {reason}, {RETRY_WAIT}초 뒤 다시 시도")
    time.sleep(RETRY_WAIT)
    return requests.get(url, **kwargs)


# Travelpayouts ---------------------------------------------------------------
def collect_travelpayouts():
    token = env("TP_TOKEN")
    rows = []
    for r in ROUTES:
        for month in TP_MONTHS:
            resp = get_retry(
                "https://api.travelpayouts.com/aviasales/v3/prices_for_dates",
                headers={"X-Access-Token": token},
                params={
                    "origin": "ICN",
                    "destination": r["tp"],
                    "departure_at": month,
                    "one_way": "true",
                    "currency": "krw",
                    "sorting": "price",
                    "limit": 30,
                },
                timeout=20,
            )
            resp.raise_for_status()
            data = resp.json()
            if not data.get("success"):
                print(f"  [TP] {r['route']} {month} 실패: {data}")
                continue
            for f in data.get("data", []):
                rows.append({
                    "route": r["route"],
                    "origin_airport": f.get("origin_airport"),
                    "destination_airport": f.get("destination_airport"),
                    "departure_at": f.get("departure_at"),
                    "airline": f.get("airline"),
                    "flight_number": str(f.get("flight_number") or ""),
                    "price": int(f["price"]),
                    "transfers": f.get("transfers"),
                    "gate": f.get("gate"),
                })
            time.sleep(0.5)
    n = insert("prices", rows)
    print(f"  [TP] prices {n}행 저장")
    return n


# SerpApi ---------------------------------------------------------------------
def collect_serpapi():
    key = env("SERPAPI_KEY")
    insight_rows, history_rows = [], []
    for r in ROUTES:
        base = {
            "engine": "google_flights",
            "departure_id": "ICN",
            "arrival_id": r["serp"],
            "outbound_date": SERP_OUTBOUND,
            "return_date": SERP_RETURN,
            "type": "1",            # 왕복 (편도는 인사이트가 비어 옴)
            "currency": "KRW",
            "api_key": key,
        }
        # 구글이 가끔 인사이트를 빼고 줄 때가 있어, 비어 있으면 언어·지역을 바꿔 한 번만 다시 묻습니다.
        # (재시도는 인사이트가 없을 때만 하므로 SerpApi는 많아야 1회 더 씁니다)
        pi, data = None, {}
        for attempt, extra in enumerate([{"hl": "ko"}, {"hl": "en", "gl": "us"}]):
            resp = get_retry("https://serpapi.com/search.json", params={**base, **extra}, timeout=60)
            resp.raise_for_status()
            data = resp.json()
            if data.get("error"):
                print(f"  [SERP] {r['route']} 오류: {data['error']}")
                break
            pi = data.get("price_insights")
            if pi:
                if attempt:
                    print(f"  [SERP] {r['route']} 재시도로 인사이트 확보")
                break
            print(f"  [SERP] {r['route']} 인사이트 없음 (시도 {attempt + 1}, 항공편 {len(data.get('other_flights', []))}개)")
            time.sleep(1)
        if not pi:
            continue

        typical = pi.get("typical_price_range") or [None, None]
        insight_rows.append({
            "route": r["route"],
            "outbound_date": SERP_OUTBOUND,
            "return_date": SERP_RETURN,
            "lowest_price": pi.get("lowest_price"),
            "price_level": pi.get("price_level"),
            "typical_low": typical[0],
            "typical_high": typical[1],
        })

        # 같은 날짜가 두 번 들어오면 upsert가 실패하므로 날짜별로 하나만 남깁니다.
        by_date = {}
        for ts, price in pi.get("price_history") or []:
            if ts > 10**11:          # 밀리초로 오는 경우 대비
                ts //= 1000
            d = datetime.fromtimestamp(ts, KST).date().isoformat()
            by_date[d] = price
        for d, price in by_date.items():
            history_rows.append({
                "route": r["route"],
                "outbound_date": SERP_OUTBOUND,
                "return_date": SERP_RETURN,
                "date": d,
                "price": int(price),
            })
        time.sleep(1)

    n_ins = insert("price_insights", insight_rows)
    print(f"  [SERP] price_insights {n_ins}행 저장")
    n = upsert("price_history", history_rows, ["route", "outbound_date", "return_date", "date"])
    print(f"  [SERP] price_history {n}행 저장(덮어쓰기 포함)")
    if n_ins < len(ROUTES):
        # 일부 노선만 인사이트가 빠진 경우: 실패는 아니지만 기록에 남깁니다.
        print(f"  [SERP] 인사이트 {len(ROUTES) - n_ins}개 노선 누락")
    return n_ins


# 수출입은행 환율 --------------------------------------------------------------
def collect_fx():
    # 실행이 늦어져 자정을 넘기거나 주말이 끼어도 빠지는 날이 없도록 최근 3일을 함께 조회합니다.
    # 이미 저장된 날짜는 덮어쓰기라 중복되지 않습니다.
    today = datetime.now(KST).date()
    rows = []
    for back in range(3):
        day = today - timedelta(days=back)
        resp = get_retry(
            "https://oapi.koreaexim.go.kr/site/program/financial/exchangeJSON",
            params={"authkey": env("EXIM_KEY"), "searchdate": day.strftime("%Y%m%d"), "data": "AP01"},
            timeout=20,
        )
        resp.raise_for_status()
        data = resp.json()
        if not data:
            print(f"  [FX] {day} 환율 없음 (주말·공휴일이거나 11시 이전)")
            continue
        rows += [
            {"date": day.isoformat(),
             "currency": x["cur_unit"],
             "rate": float(x["deal_bas_r"].replace(",", ""))}
            for x in data
            if x.get("cur_unit") in FX_KEEP
        ]
    n = upsert('fx_rates', rows, ['date', 'currency'])
    print(f"  [FX] fx_rates {n}행 저장")
    return n


# 수집 감시 --------------------------------------------------------------------
def _rest_get(table, params):
    key = env("SUPABASE_KEY")
    headers = {"apikey": key}
    if key.startswith("eyJ"):
        headers["Authorization"] = f"Bearer {key}"
    r = requests.get(f"{env('SUPABASE_URL').rstrip('/')}/rest/v1/{table}",
                     params=params, headers=headers, timeout=20)
    r.raise_for_status()
    return r.json()


def check_missed():
    """마지막 구글 인사이트 수집 시각을 보고, 너무 오래됐으면 경고 문구를 돌려줍니다.
    GitHub 예약이 아예 실행되지 않으면 빨간불도 켜지지 않으므로, 다음 실행에서 잡아냅니다."""
    try:
        rows = _rest_get("price_insights", {"select": "collected_at",
                                            "order": "collected_at.desc", "limit": 1})
    except Exception as e:
        print(f"  [감시] 마지막 수집 시각 확인 실패: {e}")
        return None
    if not rows:
        return None
    last = datetime.fromisoformat(rows[0]["collected_at"].replace("Z", "+00:00")).astimezone(KST)
    hours = (datetime.now(KST) - last).total_seconds() / 3600
    print(f"  [감시] 마지막 인사이트 수집 {last:%m/%d %H:%M} ({hours:.0f}시간 전)")
    if hours > MISSED_HOURS:
        return f"마지막 인사이트 수집이 {hours:.0f}시간 전({last:%m/%d %H:%M})입니다. 예약 실행이 빠졌을 수 있습니다."
    return None


def log_run(rows):
    """실행 결과를 collect_runs에 남깁니다. 테이블이 없어도 수집은 계속합니다."""
    try:
        insert("collect_runs", rows)
    except Exception as e:
        print(f"  [감시] 수집 기록 저장 실패 (schema_runs.sql을 실행했는지 확인): {e}")


# 실행 -------------------------------------------------------------------------
def main():
    load_env()
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=["auto", "light", "full"], default="auto")
    mode = parser.parse_args().mode
    if mode == "auto":
        mode = "full" if datetime.now(KST).hour >= 12 else "light"

    started = datetime.now(KST)
    print(f"수집 시작 {started:%Y-%m-%d %H:%M} KST, 모드: {mode}")
    trigger = os.environ.get("GITHUB_EVENT_NAME", "local")    # schedule / workflow_dispatch / local
    missed = check_missed()          # 이번 수집 전에 확인해야 '빠진 시간'이 보입니다
    if missed:
        print(f"  [감시] 경고: {missed}")

    jobs = [("Travelpayouts", collect_travelpayouts)]
    if mode == "full":
        jobs += [("SerpApi", collect_serpapi), ("환율", collect_fx)]

    failed, runs = [], []
    for name, job in jobs:
        t0 = time.time()
        try:
            n = job()
            runs.append({"source": name, "status": "성공", "rows": n, "error": None})
        except Exception as e:      # 한 소스가 실패해도 나머지는 계속 수집
            print(f"  [{name}] 실패: {e}")
            failed.append(name)
            runs.append({"source": name, "status": "실패", "rows": 0, "error": str(e)[:500]})
        runs[-1]["seconds"] = round(time.time() - t0, 1)
    if missed:
        runs.append({"source": "감시", "status": "경고", "rows": 0, "error": missed, "seconds": 0})
    log_run([{**x, "started_at": started.isoformat(), "mode": mode, "trigger": trigger} for x in runs])

    if failed or missed:
        if failed:
            print("실패한 소스:", ", ".join(failed))
        sys.exit(1)                 # GitHub Actions에 빨간불 → 저장소 주인에게 메일 알림
    print("완료")


if __name__ == "__main__":
    main()
