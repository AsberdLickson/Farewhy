"""화면용 시각화 도우미: 색상 규칙, 표 스타일, 기후·일정 차트.

색 규칙 (한 화면 안에서 같은 뜻 = 같은 색)
- 가격 하락(좋음) 초록 / 가격 상승(나쁨) 빨강 / 변화 거의 없음 회색 — 화살표(▲▼)도 함께 써서 색만으로 구분하지 않음
- 판단: 살 만함 초록 · 지켜보기 노랑 · 기다리기 빨강
- 차트: 기온 주황, 비 파랑, 낮 길이 노랑, 여행일 파랑, 현지 공휴일 주황, 축제 보라 (색각이상 검증 통과 조합)
"""
from datetime import date, timedelta

import altair as alt
import pandas as pd

import destinations as dest

GOOD, GOOD_BG = "#006c10", "#e5f4e4"
BAD, BAD_BG = "#b42318", "#fbebeb"
WARN, WARN_BG = "#8a5a00", "#f9eeda"
MUTED, GRID, AXIS = "#666666", "#e7e7e7", "#c2c2c2"
BLUE, ORANGE, VIOLET, YELLOW = "#257de0", "#f47230", "#6a4ce2", "#f2a600"
FLAT = 1.0      # ±1% 미만은 '변화 거의 없음'

VERDICT_ICON = {"살 만함": "✅ 살 만함", "지켜보기": "👀 지켜보기", "기다리기": "⏳ 기다리기"}


def change_text(chg):
    if chg is None:
        return "-"
    if abs(chg) < FLAT:
        return f"– {chg:+.1f}%"
    return f"{'▲' if chg > 0 else '▼'} {chg:+.1f}%"


def _cell(bg, fg):
    return f"background-color: {bg}; color: {fg}; font-weight: 600"


def style_change(v):
    if not isinstance(v, str) or v == "-":
        return ""
    if v.startswith("▲"):
        return _cell(BAD_BG, BAD)
    if v.startswith("▼"):
        return _cell(GOOD_BG, GOOD)
    return f"color: {MUTED}"


def style_verdict(v):
    if "살 만함" in v:
        return _cell(GOOD_BG, GOOD)
    if "기다리기" in v:
        return _cell(BAD_BG, BAD)
    if "지켜보기" in v:
        return _cell(WARN_BG, WARN)
    return ""


def style_position(v):
    # '비싼 편' 안에 '싼 편'이 들어 있으므로 반드시 '비싼 편'을 먼저 확인
    if "비싼 편" in v:
        return _cell(BAD_BG, BAD)
    if "싼 편" in v:
        return _cell(GOOD_BG, GOOD)
    return f"color: {MUTED}"


def style_summary(df):
    """오늘의 판단 표: 색을 먼저 보고 숫자를 읽게 합니다."""
    sty = df.style
    sty = sty.map(style_verdict, subset=["판단"]) if hasattr(sty, "map") else sty.applymap(style_verdict, subset=["판단"])
    for col, fn in (("7일 변화", style_change), ("최근 60일 위치", style_position)):
        sty = sty.map(fn, subset=[col]) if hasattr(sty, "map") else sty.applymap(fn, subset=[col])
    return sty


# 기후 차트 -----------------------------------------------------------------
def _climate_rows(route):
    months = dest.climate().get(route, {}).get("months", {})
    seoul = dest.climate().get("SEOUL", {}).get("months", {})
    rows = []
    for m in range(1, 13):
        c = months.get(str(m))
        if not c:
            continue
        rows.append({"월": m, "월표시": f"{m}월", "최고": c["tmax"], "최저": c["tmin"],
                     "비 오는 날": c["rain_days"], "강수량": c["precip"],
                     "서울 최고": seoul.get(str(m), {}).get("tmax"),
                     "낮 길이": round(dest.day_length(dest.DEST[route]["lat"], date(2026, m, 15)), 2),
                     "서울 낮 길이": round(dest.day_length(dest.SEOUL["lat"], date(2026, m, 15)), 2)})
    return pd.DataFrame(rows)


def climate_band(route, trip_month, height=170, compact=False):
    """월별 최저~최고 기온 띠 + 여행 월 강조 (+ 서울 최고기온 점선)."""
    df = _climate_rows(route)
    if df.empty:
        return None
    x = alt.X("월:O", title=None, axis=alt.Axis(labelAngle=0, labelExpr="datum.value + '월'",
                                                 labelColor=MUTED, tickColor=AXIS, domainColor=AXIS))
    y_scale = alt.Scale(zero=False, nice=True)
    tip = [alt.Tooltip("월표시:N", title="월"), alt.Tooltip("최고:Q", format=".1f", title="최고 ℃"),
           alt.Tooltip("최저:Q", format=".1f", title="최저 ℃"), alt.Tooltip("비 오는 날:Q", format=".0f")]
    band = alt.Chart(df).mark_area(opacity=0.22, color=ORANGE).encode(
        x=x, y=alt.Y("최저:Q", title=None if compact else "기온(℃)", scale=y_scale,
                     axis=alt.Axis(gridColor=GRID, labelColor=MUTED, domain=False, tickCount=4)),
        y2="최고:Q", tooltip=tip)
    hi = alt.Chart(df).mark_line(color=ORANGE, strokeWidth=2).encode(x=x, y="최고:Q", tooltip=tip)
    lo = alt.Chart(df).mark_line(color=ORANGE, strokeWidth=1.5, opacity=0.6).encode(x=x, y="최저:Q", tooltip=tip)
    trip = df[df["월"] == trip_month]
    pts = alt.Chart(trip).mark_point(filled=True, size=90, color=ORANGE, stroke="white", strokeWidth=2).encode(
        x=x, y="최고:Q", tooltip=tip)
    pts_lo = alt.Chart(trip).mark_point(filled=True, size=70, color=ORANGE, stroke="white", strokeWidth=2).encode(
        x=x, y="최저:Q", tooltip=tip)
    labels = alt.Chart(trip).mark_text(dy=-12, fontWeight="bold", color="#191919").encode(
        x=x, y="최고:Q", text=alt.Text("최고:Q", format=".0f"))
    labels_lo = alt.Chart(trip).mark_text(dy=14, color="#191919").encode(
        x=x, y="최저:Q", text=alt.Text("최저:Q", format=".0f"))
    rule = alt.Chart(trip).mark_rule(color=AXIS, strokeDash=[3, 3]).encode(x=x)
    # 선 이름을 선 옆에 직접 표시 (1월 쪽)
    first = df[df["월"] == df["월"].min()]
    name_hi = alt.Chart(first).mark_text(align="left", dx=4, dy=-10, fontSize=11, color=ORANGE,
                                         fontWeight="bold").encode(x=x, y="최고:Q", text=alt.value("평균 최고기온"))
    name_lo = alt.Chart(first).mark_text(align="left", dx=4, dy=12, fontSize=11, color="#c4501c").encode(
        x=x, y="최저:Q", text=alt.value("평균 최저기온"))
    layers = [rule, band, hi, lo, pts, pts_lo, labels, labels_lo, name_hi, name_lo]
    if not compact and df["서울 최고"].notna().any():
        layers.insert(1, alt.Chart(df).mark_line(color=MUTED, strokeDash=[4, 3], strokeWidth=1.5).encode(
            x=x, y="서울 최고:Q", tooltip=[alt.Tooltip("서울 최고:Q", format=".1f", title="서울 최고 ℃")]))
        mid = df[df["월"] == 7]
        if not mid.empty:
            layers.append(alt.Chart(mid).mark_text(dy=14, fontSize=10, color=MUTED).encode(
                x=x, y="서울 최고:Q", text=alt.value("서울 최고기온")))
    return alt.layer(*layers).properties(height=height)


def rain_bars(route, trip_month, height=150):
    df = _climate_rows(route)
    if df.empty:
        return None
    df["여행 월"] = df["월"] == trip_month
    return alt.Chart(df).mark_bar(cornerRadiusTopLeft=4, cornerRadiusTopRight=4, size=16).encode(
        x=alt.X("월:O", title=None, axis=alt.Axis(labelAngle=0, labelExpr="datum.value + '월'", labelColor=MUTED)),
        y=alt.Y("비 오는 날:Q", title="비 오는 날(일)", axis=alt.Axis(gridColor=GRID, labelColor=MUTED, tickCount=4)),
        opacity=alt.condition(alt.datum["여행 월"], alt.value(1), alt.value(0.35)),
        color=alt.value(BLUE),
        tooltip=[alt.Tooltip("월표시:N", title="월"), alt.Tooltip("비 오는 날:Q", format=".0f"),
                 alt.Tooltip("강수량:Q", format=".0f", title="강수량(mm)")],
    ).properties(height=height)


def daylight_line(route, trip_month, height=190):
    """월별 낮 시간 띠: 일출~일몰 (노랑) + 서울 일출·일몰 (회색 점선)."""
    info = dest.DEST[route]
    rows = []
    for m in range(1, 13):
        d_ = date(2026, m, 15)
        r_, s_ = dest.sun_times(info["lat"], info["lon"], info["tz"], d_)
        sr, ss = dest.sun_times(dest.SEOUL["lat"], dest.SEOUL["lon"], dest.SEOUL["tz"], d_)
        rows.append({"월": m, "일출": r_, "일몰": s_, "서울 일출": sr, "서울 일몰": ss,
                     "일출 시각": dest.clock(r_), "일몰 시각": dest.clock(s_),
                     "낮 길이": dest.hm(s_ - r_), "서울": f"{dest.clock(sr)}~{dest.clock(ss)}"})
    df = pd.DataFrame(rows)
    x = alt.X("월:O", title=None, axis=alt.Axis(labelAngle=0, labelExpr="datum.value + '월'", labelColor=MUTED))
    y = alt.Y("일출:Q", title="현지 시각", scale=alt.Scale(domain=[4, 21]),
              axis=alt.Axis(values=[6, 9, 12, 15, 18], labelExpr="datum.value + '시'",
                            gridColor=GRID, labelColor=MUTED))
    tip = ["월:O", "일출 시각:N", "일몰 시각:N", "낮 길이:N", alt.Tooltip("서울:N", title="서울 일출~일몰")]
    band = alt.Chart(df).mark_area(color=YELLOW, opacity=0.35).encode(x=x, y=y, y2="일몰:Q", tooltip=tip)
    edge_r = alt.Chart(df).mark_line(color=YELLOW, strokeWidth=2).encode(x=x, y="일출:Q", tooltip=tip)
    edge_s = alt.Chart(df).mark_line(color="#c47f00", strokeWidth=2).encode(x=x, y="일몰:Q", tooltip=tip)
    seoul_r = alt.Chart(df).mark_line(color=MUTED, strokeDash=[4, 3], strokeWidth=1.2).encode(x=x, y="서울 일출:Q")
    seoul_s = alt.Chart(df).mark_line(color=MUTED, strokeDash=[4, 3], strokeWidth=1.2).encode(x=x, y="서울 일몰:Q")
    trip = df[df["월"] == trip_month]
    t_r = alt.Chart(trip).mark_text(dy=12, fontWeight="bold", color="#191919").encode(x=x, y="일출:Q", text="일출 시각:N")
    t_s = alt.Chart(trip).mark_text(dy=-10, fontWeight="bold", color="#191919").encode(x=x, y="일몰:Q", text="일몰 시각:N")
    first = df[df["월"] == 1]
    n_r = alt.Chart(first).mark_text(align="left", dx=4, dy=12, fontSize=11, color="#8a5a00").encode(
        x=x, y="일출:Q", text=alt.value("일출"))
    n_s = alt.Chart(first).mark_text(align="left", dx=4, dy=-10, fontSize=11, color="#8a5a00").encode(
        x=x, y="일몰:Q", text=alt.value("일몰"))
    rule = alt.Chart(trip).mark_rule(color=AXIS, strokeDash=[3, 3]).encode(x=x)
    return alt.layer(rule, band, seoul_r, seoul_s, edge_r, edge_s, t_r, t_s, n_r, n_s).properties(height=height)


# 일정 시각화 ----------------------------------------------------------------
def trip_strip(route, trip_start, trip_end, pad=3, height=78):
    """여행 앞뒤 며칠을 달력 칸으로: 여행일 파랑, 현지 공휴일은 주황 테두리와 이름."""
    start, end = trip_start - timedelta(days=pad), trip_end + timedelta(days=pad)
    hol = {d: ko for d, ko, _ in dest.local_holidays(route, start, end)}
    rows, d = [], start
    while d <= end:
        trip = trip_start <= d <= trip_end
        rows.append({"날짜": d.isoformat(), "일": f"{d.month}/{d.day}",
                     "요일": "월화수목금토일"[d.weekday()],
                     "구분": "여행일" if trip else "여행 전후",
                     "공휴일": hol.get(d, ""), "휴일여부": d in hol})
        d += timedelta(days=1)
    df = pd.DataFrame(rows)
    x = alt.X("일:O", sort=list(df["일"]), title=None, axis=None)
    cells = alt.Chart(df).mark_rect(cornerRadius=4, height=34).encode(
        x=x,
        color=alt.Color("구분:N", scale=alt.Scale(domain=["여행일", "여행 전후"], range=[BLUE, "#efefef"]),
                        legend=None),
        stroke=alt.condition(alt.datum["휴일여부"], alt.value(ORANGE), alt.value("white")),
        strokeWidth=alt.condition(alt.datum["휴일여부"], alt.value(3), alt.value(1)),
        tooltip=["일:N", "요일:N", "구분:N", alt.Tooltip("공휴일:N", title="현지 공휴일")])
    day_txt = alt.Chart(df).mark_text(fontSize=11, dy=-4).encode(
        x=x, text="일:N",
        color=alt.condition(alt.datum["구분"] == "여행일", alt.value("white"), alt.value("#191919")))
    wd_txt = alt.Chart(df).mark_text(fontSize=9, dy=9).encode(
        x=x, text="요일:N",
        color=alt.condition(alt.datum["구분"] == "여행일", alt.value("white"), alt.value(MUTED)))
    hol_txt = alt.Chart(df[df["휴일여부"]]).mark_text(fontSize=10, dy=30, color=BAD, fontWeight="bold").encode(
        x=x, text="공휴일:N")
    return alt.layer(cells, day_txt, wd_txt, hol_txt).properties(height=height)


def year_timeline(route, today, days=365, height=150):
    """앞으로 1년: 현지 공휴일(주황 점)과 축제 시기(보라 띠)."""
    end = today + timedelta(days=days)
    hol = pd.DataFrame([{"날짜": d.isoformat(), "이름": ko, "구분": "현지 공휴일"}
                        for d, ko, _ in dest.local_holidays(route, today, end)])
    fest_rows = []
    for months, name, when, memo in dest.FESTIVALS.get(route, []):
        for y in (today.year, today.year + 1):
            s = date(y, min(months), 1)
            last = max(months)
            e = date(y + (last == 12), last % 12 + 1, 1) - timedelta(days=1)
            if e >= today and s <= end:
                fest_rows.append({"시작": max(s, today).isoformat(), "끝": min(e, end).isoformat(),
                                  "이름": name, "시기": when, "구분": "축제·행사"})
    fest = pd.DataFrame(fest_rows)
    x_scale = alt.Scale(domain=[alt.DateTime(year=today.year, month=today.month, date=today.day),
                                alt.DateTime(year=end.year, month=end.month, date=end.day)])
    x_axis = alt.Axis(format="%y.%m", labelColor=MUTED, tickCount=12, grid=True, gridColor=GRID)
    layers = []
    if not fest.empty:
        layers.append(alt.Chart(fest).mark_bar(height=14, cornerRadius=4, color=VIOLET, opacity=0.85).encode(
            x=alt.X("시작:T", scale=x_scale, axis=x_axis, title=None), x2="끝:T",
            y=alt.Y("구분:N", title=None, sort=["축제·행사", "현지 공휴일"], axis=alt.Axis(labelColor=MUTED)),
            tooltip=["이름:N", "시기:N"]))
    if not hol.empty:
        layers.append(alt.Chart(hol).mark_point(filled=True, size=110, color=ORANGE, stroke="white", strokeWidth=1.5,
                                                shape="diamond").encode(
            x=alt.X("날짜:T", scale=x_scale, axis=x_axis, title=None),
            y=alt.Y("구분:N", title=None, sort=["축제·행사", "현지 공휴일"], axis=alt.Axis(labelColor=MUTED)),
            tooltip=[alt.Tooltip("날짜:T", format="%Y-%m-%d"), "이름:N"]))
    if not layers:
        return None
    return alt.layer(*layers).properties(height=height)
