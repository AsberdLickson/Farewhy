"""'왜' 인사이트: 판단 하나를 여러 관점의 사실로 풀고, 관점마다 신뢰 수준을 붙입니다.

두 종류의 '왜'
  - 왜 이런 판단인가 : 규칙에서 나온 이유 → 확실하게 말할 수 있음
  - 왜 가격이 이런가 : 데이터 패턴에서 읽은 것 → 신뢰 수준과 함께만 말함

신뢰 수준은 AI가 스스로 매기지 않습니다. 데이터 양·신선도·검증 표본 수로 코드가 계산하고,
AI는 그 수준을 바꿀 수 없습니다 (explain.py가 덮어씀).
"""
from datetime import date, timedelta

import pandas as pd

import destinations as dest
from analyze import CHEAP_PCT, EXPENSIVE_PCT, NEAR_DEPARTURE, position_text

SECTIONS = ["판단 이유", "가격 위치", "최근 흐름", "노선 특성", "다른 노선 비교", "대안", "여행 정보"]
LEVELS = ["낮음", "보통", "높음"]


def _min_level(*levels):
    return min(levels, key=LEVELS.index)


def _streak(vals):
    """마지막에 같은 방향으로 연속 움직인 일수와 방향."""
    n, sign = 0, 0
    for a, b in zip(reversed(vals[:-1]), reversed(vals[1:])):
        s = (b > a) - (b < a)
        if s == 0:
            break
        if sign == 0:
            sign = s
        if s != sign:
            break
        n += 1
    return n, sign


def _dips(dates, vals):
    """하루만 10% 넘게 떨어졌다가 다음 날 회복한 '하루짜리 특가' 날짜."""
    out = []
    for i in range(1, len(vals) - 1):
        if vals[i] < vals[i - 1] * 0.9 and vals[i + 1] > vals[i] * 1.08:
            out.append((dates[i], vals[i]))
    return out


def _route_backtest(bt, route):
    if bt is None or bt.empty:
        return {}
    b = bt[bt["route"] == route]
    out = {"days": len(b), "drop_rate": round(float(b["dropped"].mean()) * 100) if len(b) else None}
    for v, ok in (("살 만함", ~b["dropped"]), ("기다리기", b["dropped"])):
        sel = b["verdict"] == v
        out[v] = (int(sel.sum()), round(float(ok[sel].mean()) * 100) if sel.any() else None)
    return out


def build(d, res, results, bt, today, trip_start, trip_end):
    """관점별 사실(dict: 관점 → [문장]), 관점별 신뢰도, 종합 신뢰도와 그 이유를 돌려줍니다."""
    route = res["route"]
    city = res["city"]
    sec = {k: [] for k in SECTIONS}
    conf = {}
    if "current" not in res:
        return sec, {k: "낮음" for k in SECTIONS}, "낮음", ["데이터가 없어 판단할 수 없음"]

    stale = (res.get("stale_days") or 0) >= 2
    h = d["history"][d["history"]["route"] == route]
    dates, vals = list(h["date"]), [int(x) for x in h["price"]]
    n_hist = res.get("history_days") or 0
    rbt = _route_backtest(bt, route)
    pct, level, cur = res.get("pct"), res.get("level"), res["current"]
    lvl_ko = {"low": "낮음", "typical": "보통", "high": "높음"}.get(level, "정보 없음")

    # 판단 이유: 규칙 그대로 (확실)
    rule = {"살 만함": f"최근 60일 중 하위 {CHEAP_PCT}% 이내이거나 구글 가격 수준이 '낮음'이면 '살 만함'으로 판단",
            "기다리기": f"상위 {100 - EXPENSIVE_PCT}% 이내이면서 구글 가격 수준도 '높음'이면 '기다리기'로 판단",
            "지켜보기": f"하위 {CHEAP_PCT}%와 상위 {100 - EXPENSIVE_PCT}% 사이이거나 두 기준이 엇갈리면 '지켜보기'로 판단"}
    sec["판단 이유"].append(f"판단 규칙: {rule.get(res['verdict'], '')}")
    sec["판단 이유"].append(f"이 노선 적용 결과: 60일 위치 {position_text(pct)}, 구글 가격 수준 '{lvl_ko}' → {res['verdict']}")
    if res["days_left"] <= NEAR_DEPARTURE:
        sec["판단 이유"].append(f"출발까지 {res['days_left']}일로 {NEAR_DEPARTURE}일 이내라 '기다리기'는 '지켜보기'로 낮춤")
    conf["판단 이유"] = "높음"

    # 가격 위치
    md = lambda x: f"{int(str(x)[5:7])}/{int(str(x)[8:10])}"
    sec["가격 위치"].append(f"현재 왕복 최저가 {cur:,}원 (대상 일정 {md(res['outbound'])}~{md(res['return'])}, 출발까지 {res['days_left']}일)")
    if pct is not None:
        sec["가격 위치"].append(f"최근 {n_hist}일 가격 중 {position_text(pct)} · 최저 {res['low_60']:,}원, 최고 {res['high_60']:,}원")
    lo, hi = res.get("typical_low"), res.get("typical_high")
    if lo and hi:
        if cur > hi:
            sec["가격 위치"].append(f"구글이 본 평소 가격대({lo:,}~{hi:,}원)의 상한보다 {round((cur - hi) / hi * 100, 1)}% 높음")
        elif cur < lo:
            sec["가격 위치"].append(f"구글이 본 평소 가격대({lo:,}~{hi:,}원)의 하한보다 {round((lo - cur) / lo * 100, 1)}% 낮음")
        else:
            sec["가격 위치"].append(f"구글이 본 평소 가격대({lo:,}~{hi:,}원) 안, 아래에서 {round((cur - lo) / (hi - lo) * 100)}% 지점")
    conf["가격 위치"] = "낮음" if stale else "높음"

    # 최근 흐름
    def chg(days):
        if len(vals) < 2:
            return None
        base = [v for dd, v in zip(dates, vals) if dd <= dates[-1] - timedelta(days=days)]
        b = base[-1] if base else vals[0]
        return round((vals[-1] - b) / b * 100, 1)
    parts = [f"{k}일 {c:+.1f}%" for k, c in ((7, chg(7)), (14, chg(14)), (30, chg(30))) if c is not None]
    if parts:
        sec["최근 흐름"].append("가격 변화: " + ", ".join(parts))
    if vals:
        i_min, i_max = vals.index(min(vals)), vals.index(max(vals))
        sec["최근 흐름"].append(f"기록상 최저 {dates[i_min].month}/{dates[i_min].day} {vals[i_min]:,}원, "
                             f"최고 {dates[i_max].month}/{dates[i_max].day} {vals[i_max]:,}원")
        n, sign = _streak(vals)
        if n >= 2:
            sec["최근 흐름"].append(f"최근 {n}일 연속 {'상승' if sign > 0 else '하락'}")
    conf["최근 흐름"] = "낮음" if stale else ("높음" if n_hist >= 30 else "보통")

    # 노선 특성 (과거 패턴)
    if len(vals) >= 10:
        daily = [abs(b - a) / a * 100 for a, b in zip(vals[:-1], vals[1:]) if a]
        sec["노선 특성"].append(f"하루 평균 등락 폭 {round(sum(daily) / len(daily), 1)}%")
        dips = _dips(dates, vals)
        if dips:
            ex = ", ".join(f"{dd.month}/{dd.day} {v:,}원" for dd, v in dips[:2])
            sec["노선 특성"].append(f"하루만 10% 넘게 떨어졌다 회복한 날 {len(dips)}번 ({ex})")
        else:
            sec["노선 특성"].append("하루만 크게 떨어졌다 회복한 날은 없었음")
    if rbt.get("drop_rate") is not None:
        sec["노선 특성"].append(f"과거 기록에서 7일 안에 3% 넘게 내린 날의 비율 {rbt['drop_rate']}% (대상 {rbt['days']}일)")
    for v in ("살 만함", "기다리기"):
        n_v, acc = rbt.get(v, (0, None))
        if n_v:
            sec["노선 특성"].append(f"이 노선에서 '{v}' 판단의 과거 정답률 {acc}% ({n_v}건)")
    scored = sum(rbt.get(v, (0, None))[0] for v in ("살 만함", "기다리기"))
    conf["노선 특성"] = "보통" if n_hist >= 30 else "낮음"

    # 다른 노선 비교
    ok = [r for r in results if r.get("change_7d") is not None]
    if len(ok) >= 3 and res.get("change_7d") is not None:
        rank_up = [r["route"] for r in sorted(ok, key=lambda r: -r["change_7d"])].index(route) + 1
        sec["다른 노선 비교"].append(f"7일 변화 {res['change_7d']:+.1f}%로 {len(ok)}개 노선 중 상승 폭 {rank_up}위")
    okp = [r for r in results if r.get("pct") is not None]
    if len(okp) >= 3 and pct is not None:
        rank_cheap = [r["route"] for r in sorted(okp, key=lambda r: r["pct"])].index(route) + 1
        sec["다른 노선 비교"].append(f"자기 기록 대비 싼 정도로 {len(okp)}개 노선 중 {rank_cheap}위")
    conf["다른 노선 비교"] = "보통" if any((r.get("stale_days") or 0) >= 2 for r in results) else "높음"

    # 대안: 편도 최신 수집분에서 가장 싼 출발일
    raw = d.get("prices_raw")
    if raw is not None and "departure_at" in raw.columns:
        p = raw[raw["route"] == route]
        if not p.empty:
            last = p[p["run"] == p["run"].max()].sort_values("price")
            best = last.iloc[0]
            dep = str(best["departure_at"])[:10]
            sec["대안"].append(f"12~2월 출발 편도 중 가장 싼 날: {dep[5:7].lstrip('0')}/{dep[8:10].lstrip('0')} "
                             f"{int(best['price']):,}원 ({best['airline']})")
            trip_p = last[last["departure_at"].astype(str).str[:10].between(str(trip_start), str(trip_end))]
            if not trip_p.empty:
                sec["대안"].append(f"여행 기간 출발 편도 최저 {int(trip_p['price'].min()):,}원")
    if res.get("oneway_now"):
        sec["대안"].append(f"편도 최저가 직전 수집 대비 {res['oneway_change']:+.1f}%")
    if sec["대안"]:
        sec["대안"].append("대안 가격은 편도 캐시 가격이라 위의 왕복 가격과 직접 비교할 수 없고, 실제 예약가와 다를 수 있음")
    conf["대안"] = "보통"

    # 여행 정보
    b = dest.briefing(route, today, trip_start, trip_end)
    if b["climate"]:
        sec["여행 정보"].append(b["climate"])
    sec["여행 정보"].append(f"일출 {b['daylight']['sunrise']} · 일몰 {b['daylight']['sunset']} "
                         f"(낮 {b['daylight']['text']}, {b['daylight']['compare']})")
    for dd, ko, _ in b["trip_holidays"][:3]:
        sec["여행 정보"].append(f"현지 공휴일 {dd.month}/{dd.day} {ko}")
    for _, name, when, memo in b["trip_festivals"][:2]:
        sec["여행 정보"].append(f"행사 {name} ({when}): {memo}")
    conf["여행 정보"] = "높음"

    # 종합 신뢰도와 이유
    why = []
    overall = res.get("confidence", "보통")
    why.append(f"구글 가격 이력 {n_hist}일" + (" (판단에 충분)" if n_hist >= 30 else " (짧음)"))
    runs = d["oneway"][d["oneway"]["route"] == route]["run"].nunique() if "oneway" in d else 0
    why.append(f"직접 수집 {runs}회" + (" (아직 짧아 계절 패턴은 판단 불가)" if runs < 60 else ""))
    if scored < 15:
        why.append(f"이 노선 규칙 검증 표본 {scored}건 (적음)")
        overall = _min_level(overall, "보통")
    else:
        why.append(f"이 노선 규칙 검증 표본 {scored}건")
    if stale:
        why.append(f"구글 인사이트가 {res['insight_day']} 이후 끊김")
        overall = "낮음"
    why.append("가격 변화의 원인(수요·항공사 판매 전략 등)은 데이터가 없어 확인 불가")
    sec = {k: v for k, v in sec.items() if v}
    return sec, conf, overall, why


def facts_text(res, sec, conf, overall, why):
    lines = [f"노선: 인천 → {res['city']}", f"판단: {res['verdict']}", ""]
    for k, items in sec.items():
        lines.append(f"[{k}] (신뢰 {conf[k]})")
        lines += [f"- {x}" for x in items]
        lines.append("")
    lines.append(f"[설명 종합 신뢰도] {overall}")
    lines += [f"- {x}" for x in why]
    return "\n".join(lines)
