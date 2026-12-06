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
from analyze import CHEAP_PCT, EXPENSIVE_PCT, FX_OF, NEAR_DEPARTURE, position_text

SECTIONS = ["판단 이유", "가격 위치", "최근 흐름", "변화 요인", "노선 특성", "다른 노선 비교", "대안", "여행 정보"]

# 가격 변화 요인의 근거 수준 (원인을 단정하지 않고, 근거가 어느 정도인지 함께 보여줌)
EVIDENCE = ["데이터로 확인", "같은 시기 관찰", "일반적 경향", "확인 불가"]

# 국제선 유류할증료 (대한항공 공지, 한국 출발 편도, 발권일 기준 · 저가 항공사는 금액이 다름)
# 출처: https://www.koreanair.com/contents/footer/customer-support/notice/2026/2612-infuel
#       매달 중순 다음 달 요율이 발표되면 한 줄 추가하세요.
FUEL_SURCHARGE = {
    # route: {발권 월: 편도 원}
    "ICN-FUK": {"2026-11": 55600, "2026-12": 50800},
    "ICN-TYO": {"2026-11": 76000, "2026-12": 69500},
    "ICN-OSA": {"2026-11": 76000, "2026-12": 69500},
    "ICN-TPE": {"2026-11": 76000, "2026-12": 69500},
    "ICN-DAD": {"2026-11": 132900, "2026-12": 120200},
    "ICN-BKK": {"2026-11": 185800, "2026-12": 169600},
}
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


def _price_on(dates, vals, day):
    """그날(없으면 그 이전 가장 가까운 날)의 가격."""
    prev = [v for dd, v in zip(dates, vals) if dd <= day]
    return prev[-1] if prev else None


def _surcharge_gap(d, route, today):
    """이번 달 할증료 변화(왕복)와, 월초 전후(전월 말일 → 이달 3일, 없으면 그 이전) 가격 변화.
    날짜는 미리 정해 둡니다: 맞는 날을 골라 고르면 우연한 일치를 근거로 착각하게 되기 때문."""
    fs = FUEL_SURCHARGE.get(route, {})
    mon = f"{today.year}-{today.month:02d}"
    prev_m = f"{today.year - (today.month == 1)}-{(today.month - 2) % 12 + 1:02d}"
    if mon not in fs or prev_m not in fs:
        return None
    diff = (fs[mon] - fs[prev_m]) * 2
    h = d["history"][d["history"]["route"] == route]
    dates, vals = list(h["date"]), [int(x) for x in h["price"]]
    first = date(today.year, today.month, 1)
    d0 = first - timedelta(days=1)
    before = _price_on(dates, vals, d0)
    after = [(dd, v) for dd, v in zip(dates, vals) if first <= dd <= first + timedelta(days=2)]
    if before is None or not after:
        return diff, None, d0, None
    d1, v1 = after[-1]
    return diff, v1 - before, d0, d1


def _surcharge_match(diff, gap):
    """같은 방향이고, 차이가 할증료 변화의 ±35% 이내면 '비슷함'."""
    if not diff or gap is None or (gap > 0) != (diff > 0):
        return False
    return abs(gap - diff) <= abs(diff) * 0.35


def factor_checklist(d, res, results, today):
    """가격 변화 요인 점검표: [{요인, 관찰, 근거}] — 원인을 단정하지 않고 근거 수준과 함께."""
    route = res["route"]
    out = []
    h = d["history"][d["history"]["route"] == route]
    dates, vals = list(h["date"]), [int(x) for x in h["price"]]
    c7 = res.get("change_7d")
    word = lambda c: "내림" if c < 0 else "오름"

    # 1. 시장 전체 vs 이 노선만 (가장 강한 단서) — 비교 대상은 '나를 뺀' 다른 노선들
    others = [r["change_7d"] for r in results if r.get("change_7d") is not None and r["route"] != route]
    if c7 is not None and len(others) >= 3:
        med = sorted(others)[len(others) // 2]
        ups, downs = sum(c >= 1 for c in others), sum(c <= -1 for c in others)
        same = downs if c7 < 0 else ups
        if abs(c7) < 1:
            txt = f"7일 변화 {c7:+.1f}%로 거의 그대로 (다른 노선 중앙값 {med:+.1f}%)"
        elif same >= len(others) - 1 and abs(c7 - med) <= 4:
            txt = (f"다른 {len(others)}개 노선 중 {same}곳도 함께 {word(c7)} (다른 노선 중앙값 {med:+.1f}%, 이 노선 {c7:+.1f}%) "
                   f"→ 함께 움직였다는 것까지 확인됨. 공통 요인(시즌·유류할증료·전반적 수요) 중 무엇인지는 미확인")
        elif abs(c7 - med) >= 5:
            txt = (f"다른 노선 중앙값 {med:+.1f}%보다 크게 {word(c7)} (이 노선 {c7:+.1f}%) "
                   f"→ 다른 노선과 다르게 움직였다는 것까지 확인됨. 어떤 고유 요인(특가·좌석 변화·현지 사정 등)인지는 미확인")
        else:
            txt = (f"이 노선 {c7:+.1f}% · 다른 노선은 오른 곳 {ups}곳, 내린 곳 {downs}곳으로 엇갈림 "
                   f"→ 공통 요인 하나로 설명하기 어려움")
        out.append({"요인": "시장 전체 vs 이 노선", "관찰": txt, "근거": "데이터로 확인"})

    # 2. 항공사 특가 패턴 (하루 급락)
    if len(vals) >= 3:
        recent = [(dd, v) for dd, v in _dips(dates, vals) if dd >= dates[-1] - timedelta(days=14)]
        jump = (vals[-1] - vals[-2]) / vals[-2] * 100 if vals[-2] else 0
        if recent:
            dd, v = recent[-1]
            out.append({"요인": "항공사 특가", "관찰": f"{dd.month}/{dd.day}에 하루만 {v:,}원으로 떨어졌다 다음 날 회복 "
                        f"→ 짧은 특가·좌석 풀림 패턴", "근거": "데이터로 확인"})
        elif jump <= -8:
            out.append({"요인": "항공사 특가", "관찰": f"마지막 하루 사이 {jump:.1f}% 급락. 특가·좌석 풀림일 수 있으며 "
                        f"다음 날 회복하면 하루짜리 특가로 볼 수 있음", "근거": "같은 시기 관찰"})

    # 3. 유류할증료 (발권일 기준, 매달 1일 바뀜)
    #    한 노선의 일치는 우연일 수 있으므로, 6개 노선 중 대부분(4곳 이상)에서
    #    '월초 전후 가격 변화 ≈ 그 노선의 할증료 변화'일 때만 '데이터로 확인'으로 올립니다.
    me = _surcharge_gap(d, route, today)
    if me:
        diff, gap, d0, d1 = me
        checks = [_surcharge_gap(d, r["route"], today) for r in results]
        checks = [c for c in checks if c and c[1] is not None]
        n_match = sum(_surcharge_match(c[0], c[1]) for c in checks)
        mon = today.month
        obs = (f"{mon}월 발권분 유류할증료 왕복 약 {diff:+,}원 (대한항공 기준, 저가 항공사는 금액이 다름)")
        if gap is not None:
            obs += (f". 이 노선 가격은 {d0.month}/{d0.day}→{d1.month}/{d1.day} "
                    + ("변화 없음" if gap == 0 else f"{gap:+,}원")
                    + (" (할증료 변화와 비슷)" if _surcharge_match(diff, gap) else " (할증료 변화와 다름)"))
        if checks:
            obs += f". 6개 노선 중 {n_match}곳에서 월초 전후 가격 변화가 각자의 할증료 변화와 비슷함"
        strong = len(checks) >= 4 and n_match >= 4 and gap is not None and _surcharge_match(diff, gap)
        out.append({"요인": "유류할증료", "관찰": obs, "근거": "데이터로 확인" if strong else "같은 시기 관찰"})

    # 4. 출발까지 남은 기간 (예약 시점)
    c30 = None
    if len(vals) >= 2:
        base = _price_on(dates, vals, dates[-1] - timedelta(days=30)) or vals[0]
        c30 = round((vals[-1] - base) / base * 100, 1)
    txt = f"출발까지 {res['days_left']}일"
    if c30 is not None:
        txt += f", 최근 30일 {c30:+.1f}%"
    txt += ". 인기 날짜는 출발이 가까울수록 오르는 경향이 있으나, 이 노선에서 검증하지는 않음"
    out.append({"요인": "출발 임박", "관찰": txt, "근거": "일반적 경향"})

    # 5. 시즌·연휴 (수요 일정)
    out_d = date.fromisoformat(res["outbound"])
    ret_d = date.fromisoformat(res["return"])
    names = []
    hol = d.get("holidays")
    if hol is not None and not hol.empty:
        near = hol[(hol["date"] >= out_d - timedelta(days=3)) & (hol["date"] <= ret_d + timedelta(days=3))]
        names += [f"한국 {x.month}/{x.day} {n}" for x, n in zip(near["date"], near["name"])]
    b = dest.briefing(route, today, out_d, ret_d)
    names += [f"현지 {x.month}/{x.day} {ko}" for x, ko, _ in b["trip_holidays"][:2]]
    names += [f"{n}" for _, n, _, _ in b["trip_festivals"][:1]]
    if names:
        out.append({"요인": "시즌·연휴", "관찰": "여행 기간 앞뒤 일정: " + ", ".join(names[:4]) +
                    ". 연말 연휴 출발은 수요가 많아 비싼 편인 경향", "근거": "일반적 경향"})
    out.append({"요인": "작년 같은 시기", "관찰": "작년 가격 데이터가 없어 올해가 계절 대비 싼지 비싼지는 판단 불가",
                "근거": "확인 불가"})

    # 6. 환율 (여행 수요에 주는 간접 요인)
    cur_name = FX_OF.get(route)
    fx = d["fx"][d["fx"]["currency"] == cur_name] if "fx" in d else None
    if fx is not None and len(fx) >= 2:
        fd, fv = list(fx["date"]), list(fx["rate"])
        base = _price_on(fd, fv, fd[-1] - timedelta(days=30)) or fv[0]
        fc = round((fv[-1] - base) / base * 100, 1)
        label = {"JPY(100)": "엔화(100엔)", "THB": "바트", "USD": "달러(현지 통화 대신)"}.get(cur_name, cur_name)
        out.append({"요인": "환율", "관찰": f"{label} {fd[0].month}/{fd[0].day} 이후 {fc:+.1f}% "
                    f"({'원화 대비 약해져 현지 경비가 싸짐' if fc < 0 else '원화 대비 강해져 현지 경비가 비싸짐'}). "
                    f"여행 수요를 통해 항공권 가격에 간접 영향을 줄 수 있음", "근거": "같은 시기 관찰"})

    # 7. 데이터가 없는 요인은 없다고 밝힘
    out.append({"요인": "국제정세·사건사고·기상·경기", "관찰": "뉴스·사건·경기 데이터를 아직 연결하지 않아 판단 불가",
                "근거": "확인 불가"})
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

    # 변화 요인: 원인 후보와 근거 수준 (단정하지 않음)
    for f in factor_checklist(d, res, results, today):
        sec["변화 요인"].append(f"[{f['근거']}] {f['요인']}: {f['관찰']}")
    conf["변화 요인"] = "보통"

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
    why.append("가격 변화의 원인은 후보와 근거 수준으로만 제시 (뉴스·사건·경기 데이터는 미연결)")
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
