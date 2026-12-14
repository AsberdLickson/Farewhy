"""판단 로직: 노선별로 '살 만함 / 지켜보기 / 기다리기'와 근거를 만듭니다.

- 판단 대상: SerpApi로 매일 조회하는 고정 왕복 일정(collect.py의 SERP_OUTBOUND~SERP_RETURN)
- 근거: ① 구글 가격 수준(low/typical/high) ② 최근 60일 가격 중 현재 가격의 백분위
        ③ 출발까지 남은 일수 ④ 최근 7일 가격 변화 ⑤ 환율·공휴일 (설명용)
- 백테스트: 가격 이력으로 '그날 이 규칙대로 판단했다면 7일 뒤 맞았을까'를 계산합니다.

단독 실행하면 터미널에 결과를 출력합니다:  py analyze.py
"""
import os
from datetime import date, datetime, timedelta, timezone

import pandas as pd
import requests

from collect import ROUTES, SERP_OUTBOUND, SERP_RETURN
from db import load_env

KST = timezone(timedelta(hours=9))
CITY = {"ICN-TYO": "도쿄", "ICN-OSA": "오사카", "ICN-FUK": "후쿠오카",
        "ICN-TPE": "타이베이", "ICN-BKK": "방콕", "ICN-DAD": "다낭"}
FX_OF = {r["route"]: r["fx"] for r in ROUTES}

# 판단 기준 (발표 때 근거로 설명할 숫자들)
CHEAP_PCT = 25          # 최근 60일 중 하위 25% 이하 → 싼 편
EXPENSIVE_PCT = 75      # 상위 25% 이상 → 비싼 편
NEAR_DEPARTURE = 14     # 출발 14일 이내면 기다리기 위험 → 기다리기를 지켜보기로 낮춤
WINDOW_DAYS = 60
DROP = 0.03             # 백테스트에서 '내렸다'로 보는 기준 (3% 이상 하락)


# 데이터 읽기 ---------------------------------------------------------------
def _fetch(table, select="*"):
    url = f"{os.environ['SUPABASE_URL'].rstrip('/')}/rest/v1/{table}"
    key = os.environ["SUPABASE_KEY"]
    headers = {"apikey": key}
    if key.startswith("eyJ"):
        headers["Authorization"] = f"Bearer {key}"
    rows, offset = [], 0
    while True:
        r = requests.get(url, params={"select": select, "limit": 1000, "offset": offset},
                         headers=headers, timeout=30)
        r.raise_for_status()
        page = r.json()
        rows += page
        if len(page) < 1000:
            return pd.DataFrame(rows)
        offset += 1000


def load_data():
    d = {
        "insights": _fetch("price_insights"),
        "history": _fetch("price_history", "route,outbound_date,return_date,date,price"),
        "prices": _fetch("prices", "collected_at,route,price,departure_at,airline"),
        "fx": _fetch("fx_rates"),
        "holidays": _fetch("holidays"),
    }
    try:                                  # ④단계 테이블: 아직 없어도 화면은 동작
        d["reports"] = _fetch("reports")
    except Exception:
        d["reports"] = pd.DataFrame()
    try:                                  # 수집 기록 (schema_runs.sql 실행 후 생김)
        d["runs"] = _fetch("collect_runs")
    except Exception:
        d["runs"] = pd.DataFrame()
    return prepare(d)


def prepare(d):
    """문자열을 날짜·숫자로 바꾸고, 판단 대상 일정만 남깁니다."""
    ins = d["insights"].copy()
    ins["collected_at"] = pd.to_datetime(ins["collected_at"], utc=True).dt.tz_convert(KST)
    ins["day"] = ins["collected_at"].dt.date
    d["insights"] = ins

    h = d["history"].copy()
    h = h[(h["outbound_date"] == SERP_OUTBOUND) & (h["return_date"] == SERP_RETURN)]
    h["date"] = pd.to_datetime(h["date"]).dt.date
    d["history"] = h.sort_values(["route", "date"])

    p = d["prices"].copy()
    p["collected_at"] = pd.to_datetime(p["collected_at"], utc=True).dt.tz_convert(KST)
    p["run"] = p["collected_at"].dt.floor("10min")
    d["prices_raw"] = p
    d["oneway"] = (p.groupby(["route", "run"])["price"].min().reset_index()
                   .sort_values(["route", "run"]))

    fx = d["fx"].copy()
    fx["date"] = pd.to_datetime(fx["date"]).dt.date
    fx["rate"] = fx["rate"].astype(float)
    d["fx"] = fx.sort_values("date")

    rep = d.get("reports", pd.DataFrame())
    if not rep.empty:
        rep = rep.copy()
        rep["day"] = pd.to_datetime(rep["day"]).dt.date
        rep = rep.sort_values("day")
    d["reports"] = rep

    runs = d.get("runs", pd.DataFrame())
    if runs is not None and not runs.empty:
        runs = runs.copy()
        runs["started_at"] = pd.to_datetime(runs["started_at"], utc=True).dt.tz_convert(KST)
        runs = runs.sort_values("started_at", ascending=False)
    d["runs"] = runs if runs is not None else pd.DataFrame()

    hol = d["holidays"].copy()
    hol["date"] = pd.to_datetime(hol["date"]).dt.date
    d["holidays"] = hol
    return d


def position_text(pct):
    """백분위를 읽기 쉬운 말로: 12 → '하위 12% (싼 편)', 70 → '상위 30% (중간)'"""
    if pct is None:
        return "-"
    tag = "싼 편" if pct <= CHEAP_PCT else ("비싼 편" if pct >= EXPENSIVE_PCT else "중간")
    return f"하위 {pct}% ({tag})" if pct <= 50 else f"상위 {100 - pct}% ({tag})"


# 판단 규칙 -----------------------------------------------------------------
def percentile(current, past):
    """과거 가격 중 현재보다 싼 날의 비율(%). 낮을수록 지금이 싼 편."""
    past = [x for x in past if x is not None]
    if not past:
        return None
    return round(sum(x < current for x in past) / len(past) * 100)


def verdict_from(pct, level, days_left):
    """백분위·구글 가격 수준·남은 일수로 판단합니다. 백테스트도 같은 함수를 씁니다."""
    if pct is None:
        return "지켜보기"
    if pct <= CHEAP_PCT or level == "low":
        v = "살 만함"
    elif pct >= EXPENSIVE_PCT and level in ("high", None):
        v = "기다리기"
    else:
        v = "지켜보기"
    if v == "기다리기" and days_left is not None and days_left <= NEAR_DEPARTURE:
        v = "지켜보기"
    return v


def _change(series_dates, series_vals, days):
    """마지막 값과 days일 전(없으면 가장 가까운 이전 값) 대비 변화율(%)."""
    if len(series_vals) < 2:
        return None
    last_d, last_v = series_dates[-1], series_vals[-1]
    target = last_d - timedelta(days=days)
    prev = [v for dd, v in zip(series_dates, series_vals) if dd <= target]
    base = prev[-1] if prev else series_vals[0]
    return round((last_v - base) / base * 100, 1) if base else None


def judge_route(d, route, today=None):
    today = today or datetime.now(KST).date()
    out_d = date.fromisoformat(SERP_OUTBOUND)
    ret_d = date.fromisoformat(SERP_RETURN)
    days_left = (out_d - today).days

    ins = d["insights"][d["insights"]["route"] == route].sort_values("collected_at")
    h = d["history"][d["history"]["route"] == route]
    res = {"route": route, "city": CITY.get(route, route), "days_left": days_left,
           "outbound": SERP_OUTBOUND, "return": SERP_RETURN, "reasons": []}

    if ins.empty and h.empty:
        res.update(verdict="데이터 없음", confidence="없음")
        return res

    last = ins.iloc[-1] if not ins.empty else None
    current = int(last["lowest_price"]) if last is not None and pd.notna(last["lowest_price"]) \
        else int(h["price"].iloc[-1])
    level = last["price_level"] if last is not None else None
    insight_day = last["day"] if last is not None else None
    stale_days = (today - insight_day).days if insight_day else None

    dates, vals = list(h["date"]), [int(x) for x in h["price"]]
    past = [v for dd, v in zip(dates, vals)
            if insight_day is None or dd < insight_day][-WINDOW_DAYS:]
    pct = percentile(current, past)
    verdict = verdict_from(pct, level, days_left)

    # 신뢰도: 데이터가 오래됐거나 이력이 짧으면 낮춥니다
    if stale_days is not None and stale_days >= 2:
        confidence = "낮음"
    elif len(past) < 30:
        confidence = "보통"
    else:
        confidence = "높음"

    res.update(
        verdict=verdict, confidence=confidence, current=current, level=level,
        typical_low=int(last["typical_low"]) if last is not None and pd.notna(last["typical_low"]) else None,
        typical_high=int(last["typical_high"]) if last is not None and pd.notna(last["typical_high"]) else None,
        pct=pct, insight_day=insight_day, stale_days=stale_days,
        change_7d=_change(dates, vals, 7), low_60=min(past) if past else None,
        high_60=max(past) if past else None, history_days=len(past),
    )

    # 근거 문장 (화면과 LLM 설명의 입력으로 같이 씁니다)
    r = res["reasons"]
    lvl_ko = {"low": "낮음", "typical": "보통", "high": "높음"}.get(level, "정보 없음")
    if res["typical_low"]:
        r.append(f"구글 가격 수준 '{lvl_ko}' (평소 {res['typical_low']:,}~{res['typical_high']:,}원)")
    if pct is not None:
        r.append(f"최근 {len(past)}일 가격 중 {position_text(pct)} · "
                 f"이 기간 최저 {res['low_60']:,}원, 최고 {res['high_60']:,}원")
        if level == "high" and pct <= CHEAP_PCT:
            r.append("구글은 이 노선 평소 대비 '높음'으로 보지만, 이 일정의 최근 가격 흐름에서는 싼 편")
        elif level == "low" and pct >= EXPENSIVE_PCT:
            r.append("구글은 '낮음'으로 보지만, 이 일정의 최근 가격 흐름에서는 비싼 편")
    if res["change_7d"] is not None:
        r.append(f"최근 7일 가격 변화 {res['change_7d']:+.1f}%")
    r.append(f"출발까지 {days_left}일" + (" — 출발이 가까워 더 기다리기는 위험" if days_left <= NEAR_DEPARTURE else ""))
    near = d["holidays"][(d["holidays"]["date"] >= out_d - timedelta(days=3)) &
                         (d["holidays"]["date"] <= ret_d + timedelta(days=3))]
    if not near.empty:
        names = ", ".join(f"{x.month}/{x.day} {n}" for x, n in zip(near["date"], near["name"]))
        r.append(f"여행 기간 앞뒤 공휴일: {names} (연말 연휴 기간)")
    fx = d["fx"][d["fx"]["currency"] == FX_OF.get(route)]
    if len(fx) >= 2:
        fx_dates, fx_vals = list(fx["date"]), list(fx["rate"])
        fx_chg = _change(fx_dates, fx_vals, 7)
        base_d = max([x for x in fx_dates if x <= fx_dates[-1] - timedelta(days=7)], default=fx_dates[0])
        res["fx_change_7d"] = fx_chg
        r.append(f"{FX_OF[route]} 환율 {base_d.month}/{base_d.day} 대비 {fx_chg:+.1f}% "
                 f"({fx_vals[-1]:,.2f}원, 현지 경비 참고용)")
    if stale_days and stale_days >= 2:
        r.append(f"구글 인사이트가 {insight_day} 이후 제공되지 않아 판단 신뢰도가 낮음")

    ow = d["oneway"][d["oneway"]["route"] == route]
    if len(ow) >= 2:
        res["oneway_now"] = int(ow["price"].iloc[-1])
        res["oneway_prev"] = int(ow["price"].iloc[-2])
        res["oneway_change"] = round((res["oneway_now"] - res["oneway_prev"]) / res["oneway_prev"] * 100, 1)
    return res


def judge_all(d, today=None):
    return [judge_route(d, r["route"], today) for r in ROUTES]


# 백테스트 ------------------------------------------------------------------
def backtest(d, horizon=7, min_history=21):
    """가격 이력의 각 날짜에서 규칙대로 판단했다면 맞았는지 계산합니다.

    - 기다리기: 이후 horizon일 안에 3% 이상 내린 적이 있으면 정답
    - 살 만함 : 이후 horizon일 안에 3% 이상 내린 적이 없으면 정답
    - 지켜보기: 채점하지 않음
    - 기준선  : 매일 '지금 사라'고 했을 때의 정답률
    구글 가격 수준은 과거 날짜별로 없으므로 백분위와 남은 일수만 씁니다.
    """
    out_d = date.fromisoformat(SERP_OUTBOUND)
    rows = []
    for route, g in d["history"].groupby("route"):
        dates, vals = list(g["date"]), [int(x) for x in g["price"]]
        for i in range(min_history, len(vals) - horizon):
            cur = vals[i]
            pct = percentile(cur, vals[max(0, i - WINDOW_DAYS):i])
            v = verdict_from(pct, None, (out_d - dates[i]).days)
            dropped = min(vals[i + 1:i + 1 + horizon]) < cur * (1 - DROP)
            rows.append({"route": route, "date": dates[i], "verdict": v, "pct": pct,
                         "dropped": dropped})
    bt = pd.DataFrame(rows)
    if bt.empty:
        return bt, {}
    scored = bt[bt["verdict"] != "지켜보기"].copy()
    scored["correct"] = ((scored["verdict"] == "기다리기") & scored["dropped"]) | \
                        ((scored["verdict"] == "살 만함") & ~scored["dropped"])
    summary = {
        "days": len(bt),
        "scored": len(scored),
        "accuracy": round(float(scored["correct"].mean()) * 100, 1) if len(scored) else None,
        "buy_n": int((scored["verdict"] == "살 만함").sum()),
        "buy_acc": round(float(scored.loc[scored["verdict"] == "살 만함", "correct"].mean()) * 100, 1)
        if (scored["verdict"] == "살 만함").any() else None,
        "wait_n": int((scored["verdict"] == "기다리기").sum()),
        "wait_acc": round(float(scored.loc[scored["verdict"] == "기다리기", "correct"].mean()) * 100, 1)
        if (scored["verdict"] == "기다리기").any() else None,
        # 공정한 비교: '살 만함'은 항상 지금 사라(안 내린 날 비율)와,
        #             '기다리기'는 항상 기다려라(내린 날 비율)와 비교합니다.
        "baseline_acc": round(float((~bt["dropped"]).mean()) * 100, 1),
        "wait_baseline": round(float(bt["dropped"].mean()) * 100, 1),
    }
    return bt, summary


def track_record(d, horizon=7):
    """서비스가 실제로 낸 판단(reports)을 이후 실제 가격과 대조해 채점합니다.

    백테스트(backtest)는 과거 이력에 규칙을 '다시 적용한' 모의 계산이고,
    이 함수는 그날 화면에 나갔던 판단 그대로를 채점하는 '실제 기록'입니다.

    - 그날 가격  : 구글 가격 이력(price_history)의 그날 가격. 없으면 그날 인사이트 최저가
    - 이후 최저가: 판단 다음 날부터 horizon일 동안의 가격 이력 중 최저
    - 채점 기준  : 백테스트와 같음. 3% 넘게 내렸으면 기다리기 정답, 아니면 살 만함 정답
    - 차이(원)  : 그날 가격 - 이후 최저가 (오르기만 했으면 0원)
                  살 만함이면 '놓친 금액', 기다리기면 '아낀 금액'으로 읽습니다.
    - 지켜보기는 채점하지 않고 건수만 셉니다.
    - 이후 horizon일치 가격이 아직 없으면 '채점 대기'입니다.
    반환: (날짜별 표 DataFrame, 요약 dict)
    """
    rep = d.get("reports", pd.DataFrame())
    if rep is None or rep.empty:
        return pd.DataFrame(), {}
    h = d["history"]
    ins = d["insights"]
    rows = []
    for _, x in rep.iterrows():
        route, day, verdict = x["route"], x["day"], x.get("verdict")
        if verdict not in ("살 만함", "지켜보기", "기다리기"):
            continue
        g = h[h["route"] == route]
        price_of = dict(zip(g["date"], (int(v) for v in g["price"])))
        base = price_of.get(day)
        if base is None:
            gi = ins[(ins["route"] == route) & (ins["day"] == day)]["lowest_price"].dropna()
            base = int(gi.iloc[-1]) if not gi.empty else None
        future = [price_of[day + timedelta(days=k)] for k in range(1, horizon + 1)
                  if day + timedelta(days=k) in price_of]
        last_known = max(price_of) if price_of else None
        complete = last_known is not None and last_known >= day + timedelta(days=horizon) and len(future) > 0
        row = {"day": day, "route": route, "city": CITY.get(route, route), "verdict": verdict,
               "price": base, "min_after": min(future) if future else None}
        if base is None or not complete:
            row.update(status="채점 대기", correct=None, gap=None, dropped=None, min_after=None)
        else:
            dropped = row["min_after"] < base * (1 - DROP)
            gap = max(0, base - row["min_after"])
            if verdict == "지켜보기":
                status, correct = "채점 안 함", None
            else:
                correct = (verdict == "기다리기") == dropped
                status = "맞음" if correct else "틀림"
            row.update(status=status, correct=correct, gap=gap, dropped=dropped)
        rows.append(row)
    tr = pd.DataFrame(rows)
    if tr.empty:
        return tr, {}
    tr = tr.sort_values(["day", "route"], ascending=[False, True]).reset_index(drop=True)

    done = tr[tr["status"] != "채점 대기"]          # 이후 가격이 다 나온 날 (지켜보기 포함)
    scored = done[done["verdict"] != "지켜보기"]
    buy = scored[scored["verdict"] == "살 만함"]
    wait = scored[scored["verdict"] == "기다리기"]

    def pct(s):
        return round(float(s.mean()) * 100, 1) if len(s) else None

    def avg(s):
        return int(round(float(s.mean()))) if len(s) else None

    summary = {
        "기간": f"{tr['day'].min()} ~ {tr['day'].max()}",
        "판단 수": len(tr),
        "채점 수": len(scored),
        "적중 수": int(scored["correct"].sum()) if len(scored) else 0,
        "적중률(%)": pct(scored["correct"].astype(bool)) if len(scored) else None,
        "살 만함 수": len(buy),
        "살 만함 적중률(%)": pct(buy["correct"].astype(bool)) if len(buy) else None,
        "기다리기 수": len(wait),
        "기다리기 적중률(%)": pct(wait["correct"].astype(bool)) if len(wait) else None,
        "지켜보기 수": int((tr["verdict"] == "지켜보기").sum()),
        "채점 대기 수": int((tr["status"] == "채점 대기").sum()),
        # 같은 날들(지켜보기 포함, 채점 끝난 날)에 항상 같은 선택을 했을 때
        "기준선: 항상 지금 사기(%)": pct(~done["dropped"].astype(bool)) if len(done) else None,
        "기준선: 항상 기다리기(%)": pct(done["dropped"].astype(bool)) if len(done) else None,
        "살 만함 평균 놓친 금액(원)": avg(buy["gap"]),
        "기다리기 평균 아낀 금액(원)": avg(wait["gap"]),
        "전체 평균 이후 7일 하락폭(원)": avg(done["gap"]),
    }
    return tr, summary


# 단독 실행 -----------------------------------------------------------------
if __name__ == "__main__":
    load_env()
    data = load_data()
    for res in judge_all(data):
        print(f"\n[{res['city']}] {res['verdict']} (신뢰도 {res['confidence']})")
        if "current" in res:
            print(f"  왕복 {res['outbound']}~{res['return']}  현재 {res['current']:,}원")
        for line in res["reasons"]:
            print("  -", line)
    _, s = backtest(data)
    print("\n[백테스트]", s)
