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


# ---------------------------------------------------------------------------
# 브랜드 · 카드 · '왜'를 보여주는 시각화 (2026-12-06 디자인 개편)
# ---------------------------------------------------------------------------
INDIGO, INDIGO_DARK, INDIGO_BG = "#4338CA", "#1E1B4B", "#EEF0FF"
ZONE_GOOD, ZONE_MID, ZONE_BAD = "#cfe9cc", "#ececf2", "#f6d4d0"
VERDICT_COLOR = {"살 만함": (GOOD, GOOD_BG), "지켜보기": (WARN, WARN_BG), "기다리기": (BAD, BAD_BG)}

# 글꼴(Pretendard)과 카드 모양. 아이콘 글꼴(span)은 건드리지 않도록 요소를 골라서 지정합니다.
CSS = """
<style>
@import url("https://cdn.jsdelivr.net/gh/orioncactus/pretendard@v1.3.9/dist/web/variable/pretendardvariable-dynamic-subset.min.css");
html, body, .stApp, .stMarkdown, p, li, label, button, input, textarea, select,
h1, h2, h3, h4, h5, h6, [data-testid="stMetricValue"], [data-testid="stMetricLabel"] {
  font-family: "Pretendard Variable", Pretendard, -apple-system, BlinkMacSystemFont, "Apple SD Gothic Neo",
               "Malgun Gothic", sans-serif !important;
}
.block-container { padding-top: 4.6rem; max-width: 1180px; }   /* 위쪽 도구 막대에 머리말이 가리지 않게 */
[data-testid="stMain"], section.main, html { scroll-behavior: smooth; }
.fw-anchor { scroll-margin-top: 4.5rem; height: 0; }          /* 목차로 이동했을 때 도구 막대 아래에 오도록 */
.fw-chips { display:flex; flex-wrap:wrap; gap:6px; margin: 14px 0 6px; }
.fw-chips a { text-decoration:none !important; font-size:0.85rem; color:#1E1B4B !important; background:#fff;
  border:1px solid #E4E4EE; padding:5px 12px; border-radius:999px; white-space:nowrap; }
.fw-chips a:hover { border-color:#4338CA; color:#4338CA !important; background:#EEF0FF; }
.fw-toc a { display:block; text-decoration:none !important; padding:7px 10px; border-radius:10px; margin:1px 0; }
.fw-toc a:hover { background:#EEF0FF; }
.fw-toc .t { font-size:0.92rem; font-weight:600; color:#1E1B4B; }
.fw-toc .s { font-size:0.75rem; color:#6b6b80; margin-left:26px; display:block; }
.fw-top { position:fixed; right:22px; bottom:84px; z-index:999; background:#4338CA; color:#fff !important;
  text-decoration:none !important; font-size:0.85rem; font-weight:600; padding:9px 14px; border-radius:999px;
  box-shadow:0 4px 14px rgba(30,27,75,.25); }
.fw-top:hover { background:#3730A3; }
h2, h3 { letter-spacing: -0.02em; }
[data-testid="stMetricValue"] { font-size: 1.45rem; font-weight: 700; }
[data-testid="stVerticalBlockBorderWrapper"] { background: #ffffff; border-radius: 14px; }
.fw-section { font-size: 0.78rem; font-weight: 700; letter-spacing: 0.08em; color: #6366F1; margin: 0 0 2px; }
</style>
"""


def toc_chips_html(toc):
    """본문 맨 위 가로 목차: 누르면 해당 부분으로 바로 이동."""
    links = "".join(f'<a href="#{i}" target="_self">{icon} {title}</a>' for i, icon, title, _ in toc)
    return f'<nav class="fw-chips" aria-label="목차">{links}</nav>'


def toc_list_html(toc):
    """사이드바 목차: 제목 + 무엇을 볼 수 있는지 한 줄."""
    items = "".join(f'<a href="#{i}" target="_self"><span class="t">{icon}&nbsp; {title}</span>'
                    f'<span class="s">{sub}</span></a>' for i, icon, title, sub in toc)
    return (f'<div style="font-size:0.78rem;font-weight:700;letter-spacing:.08em;color:#6366F1;margin:0 0 4px">목차</div>'
            f'<nav class="fw-toc" aria-label="목차">{items}</nav>')


def criteria_html(outbound, ret):
    """판단 기준과 한계: 이 판단이 무엇을 기준으로 했고, 누구에게는 그대로 맞지 않는지."""
    md = lambda x: f"{int(x[5:7])}/{int(x[8:10])}"
    return f"""
<div style="background:{INDIGO_BG};border:1px solid #D9DCF7;border-radius:12px;padding:12px 14px;margin:6px 0 10px;font-size:0.85rem;line-height:1.6;color:#2a2a3c">
  <div style="font-weight:700;color:{INDIGO_DARK};margin-bottom:2px">📏 이 판단의 기준</div>
  성인 1명 · <b>일반석</b> · 왕복 {md(outbound)}~{md(ret)} · <b>항공사 무관</b>(저가 항공사 포함) · 경유편 포함 ·
  위탁 수하물 없는 <b>온라인 최저가</b>
  <div style="font-weight:700;color:{INDIGO_DARK};margin:8px 0 2px">⚠️ 이런 경우엔 그대로 적용하기 어려워요</div>
  · 직항만, 특정 항공사, 수하물이 필요하다면: 총비용과 가격 흐름이 다를 수 있어요<br>
  · 비즈니스석: 일반석과 다른 시장이라 이 판단을 쓰면 안 돼요<br>
  · 패키지 상품, 다른 날짜·인원: 이 판단의 범위 밖이에요
  <div style="font-size:0.78rem;color:#55556a;margin-top:8px">이 앱은 '어느 표를 살까'가 아니라 '지금이 이 노선의 싼 시기인가'를 판단해요.
  최저가를 시장 가격 수준의 대표값으로 쓰며, 항공사별 가격이 비슷하게 움직인다는 가정은 아직 검증하지 않았어요.</div>
</div>"""


EVIDENCE_STYLE = {"데이터로 확인": (GOOD, GOOD_BG), "같은 시기 관찰": ("#1d4ed8", "#e7f1fb"),
                  "일반적 경향": ("#6b4e00", "#f9eeda"), "확인 불가": ("#55556a", "#f0efec")}


def factor_table_html(rows):
    """가격 변화 요인 점검표: 요인 · 이번에 본 것 · 근거 수준(색 칩)."""
    def chip(level):
        fg, bg = EVIDENCE_STYLE.get(level, ("#55556a", "#f0efec"))
        return (f'<span style="font-size:0.75rem;font-weight:700;color:{fg};background:{bg};'
                f'padding:3px 9px;border-radius:999px;white-space:nowrap">{level}</span>')
    body = "".join(
        f'<tr><td style="padding:9px 10px;font-weight:600;color:{INDIGO_DARK};white-space:nowrap;vertical-align:top">{r["요인"]}</td>'
        f'<td style="padding:9px 10px;color:#2a2a3c;line-height:1.55">{r["관찰"]}</td>'
        f'<td style="padding:9px 10px;text-align:right;vertical-align:top">{chip(r["근거"])}</td></tr>'
        for r in rows)
    return (f'<div style="background:#fff;border:1px solid #E4E4EE;border-radius:12px;overflow-x:auto">'
            f'<table style="width:100%;min-width:560px;border-collapse:collapse;font-size:0.88rem">'
            f'<thead><tr style="background:#F4F5FB;color:#55556a;font-size:0.78rem;text-align:left">'
            f'<th style="padding:8px 10px;width:18%">요인</th><th style="padding:8px 10px;width:67%">이번에 본 것</th>'
            f'<th style="padding:8px 10px;width:15%;text-align:right">근거 수준</th></tr></thead>'
            f'<tbody>{body}</tbody></table></div>')


# 저장된 예전 설명에 남은 원인 단정 표현을 화면에서 완화 (explain.py의 CAUSAL_FIX와 같은 규칙)
_CAUSAL_FIX = [("요인이 작용한 것으로 확인돼요", "요인이 있었을 수 있지만 어떤 요인인지는 확인되지 않았어요"),
               ("요인이 작용했어요", "요인이 있었을 수 있어요")]


def soften_causal(text):
    for a, b in _CAUSAL_FIX:
        text = str(text).replace(a, b)
    return text


TO_TOP_HTML = '<a class="fw-top" href="#top" target="_self">↑ 목차</a>'


def header_html(today_text):
    """로고(물음표 궤적) + 이름 + 한 줄 소개. 인라인 SVG라 글꼴이 그대로 적용됩니다."""
    return f"""
<div style="display:flex;align-items:center;gap:14px;margin:0 0 6px">
  <svg viewBox="0 0 48 48" width="52" height="52" aria-label="언제살래 로고">
    <rect width="48" height="48" rx="12" fill="{INDIGO}"/>
    <circle cx="9.6" cy="26.4" r="1.5" fill="#fff" fill-opacity="0.45"/>
    <circle cx="12.4" cy="22.6" r="1.8" fill="#fff" fill-opacity="0.7"/>
    <path d="M16 19.2 C16 11 32.4 11 32.4 18.8 C32.4 24.6 24.2 24.9 24.2 31" fill="none" stroke="#fff"
          stroke-width="4.6" stroke-linecap="round"/>
    <circle cx="24.2" cy="38" r="2.9" fill="#34D399"/>
  </svg>
  <div style="line-height:1.15">
    <div style="font-size:1.9rem;font-weight:800;color:{INDIGO_DARK};letter-spacing:-0.03em">언제살래
      <span style="font-size:0.8rem;font-weight:700;color:#6366F1;letter-spacing:0.14em;margin-left:6px">FAREWHY</span></div>
    <div style="font-size:0.95rem;color:#55556a;margin-top:4px">지금 살까, 기다릴까 — 판단과 <b style="color:{INDIGO}">그 이유</b>를 함께 보여드려요 · {today_text}</div>
  </div>
</div>"""


def sparkline_svg(values, chg=None, w=260, h=44):
    """최근 30일 가격 흐름 미니 그래프. 끝점 색은 카드의 7일 변화와 같은 규칙(내림 초록·오름 빨강)."""
    vals = [v for v in values if v == v][-30:]
    if len(vals) < 2:
        return ""
    lo, hi = min(vals), max(vals)
    span = (hi - lo) or 1
    pts = [(round(i / (len(vals) - 1) * (w - 10) + 5, 1), round(h - 6 - (v - lo) / span * (h - 12), 1))
           for i, v in enumerate(vals)]
    end = MUTED if chg is None or abs(chg) < FLAT else (BAD if chg > 0 else GOOD)
    poly = " ".join(f"{x},{y}" for x, y in pts)
    return (f'<svg viewBox="0 0 {w} {h}" width="100%" style="display:block" aria-label="최근 30일 가격 흐름">'
            f'<polyline points="{poly}" fill="none" stroke="{INDIGO}" stroke-width="2.2" stroke-linejoin="round"/>'
            f'<circle cx="{pts[-1][0]}" cy="{pts[-1][1]}" r="4.5" fill="{end}" stroke="#fff" stroke-width="1.5"/></svg>')


def mini_gauge_svg(pct, w=260, h=20):
    """60일 위치 막대: 하위 25% 초록 · 중간 회색 · 상위 25% 빨강, 점 = 오늘."""
    if pct is None:
        return ""
    in_w = w - 16
    x = 8 + max(0, min(100, pct)) / 100 * in_w
    return (f'<svg viewBox="0 0 {w} {h}" width="100%" style="display:block" aria-label="최근 60일 중 위치">'
            f'<rect x="8" y="7" width="{in_w * .25}" height="6" rx="3" fill="{ZONE_GOOD}"/>'
            f'<rect x="{8 + in_w * .25}" y="7" width="{in_w * .5}" height="6" fill="{ZONE_MID}"/>'
            f'<rect x="{8 + in_w * .75}" y="7" width="{in_w * .25}" height="6" rx="3" fill="{ZONE_BAD}"/>'
            f'<circle cx="{x:.1f}" cy="10" r="7" fill="{INDIGO_DARK}" stroke="#fff" stroke-width="2.5"/></svg>')


def route_card_html(r, spark_values, position, conf, fav=False):
    fg, bg = VERDICT_COLOR.get(r["verdict"], (MUTED, "#f1f1f1"))
    chg = r.get("change_7d")
    if chg is None:
        chg_html = f'<span style="color:{MUTED}">7일 변화 -</span>'
    else:
        c = MUTED if abs(chg) < FLAT else (BAD if chg > 0 else GOOD)
        chg_html = f'<span style="color:{c};font-weight:700">{change_text(chg)}</span> <span style="color:{MUTED}">· 7일</span>'
    price = f"{r['current']:,}원" if r.get("current") else "-"
    star = "⭐ " if fav else ""
    return f"""
<div style="display:flex;justify-content:space-between;align-items:center">
  <span style="font-size:1.05rem;font-weight:700;color:{INDIGO_DARK}">{star}{r['city']}</span>
  <span style="font-size:0.78rem;font-weight:700;background:{bg};color:{fg};padding:3px 10px;border-radius:999px">{VERDICT_ICON.get(r['verdict'], r['verdict'])}</span>
</div>
<div style="font-size:1.45rem;font-weight:800;color:#191919;margin-top:6px;letter-spacing:-0.02em">{price}</div>
<div style="font-size:0.85rem;margin-top:1px">{chg_html}</div>
<div style="margin-top:8px">{sparkline_svg(spark_values, chg)}</div>
<div style="margin-top:2px">{mini_gauge_svg(r.get('pct'))}</div>
<div style="font-size:0.78rem;color:{MUTED};margin-top:2px">60일 중 {position} · 신뢰 {conf}</div>
"""


def zone_cuts(past, cheap_pct=25, expensive_pct=75):
    """판단 규칙과 같은 기준으로 '싼 편'·'비싼 편'이 시작되는 가격을 구합니다.
    (percentile = 과거 가격 중 지금보다 싼 날의 비율)"""
    s = sorted(v for v in past if v == v)
    if len(s) < 4:
        return None, None
    n = len(s)
    cheap = s[min(n - 1, int(n * cheap_pct / 100))]           # 이 값 이하면 하위 25%
    expensive = s[max(0, -(-n * expensive_pct // 100) - 1)]  # 이 값보다 비싸면 상위 25%
    return cheap, expensive


def position_gauge(past, current, cheap, expensive, height=118):
    """'왜' 핵심 그림: 최근 60일 가격 분포(눈금) 위에 판단 구간과 오늘 가격을 표시."""
    vals = [v for v in past if v == v]
    lo, hi = min(vals + [current]), max(vals + [current])
    pad = (hi - lo) * 0.04 or 1000
    d0, d1 = lo - pad, hi + pad
    zones = pd.DataFrame([
        {"x": d0, "x2": cheap, "구간": "싼 편 (하위 25%)"},
        {"x": cheap, "x2": expensive, "구간": "중간"},
        {"x": expensive, "x2": d1, "구간": "비싼 편 (상위 25%)"}])
    zones["mid"] = (zones["x"] + zones["x2"]) / 2
    scale = alt.Scale(domain=[d0, d1], nice=False)
    axis = alt.Axis(title=None, labelExpr="format(datum.value / 10000, ',.0f') + '만'", labelColor=MUTED,
                    tickCount=6, grid=False, domain=False)
    zcolor = alt.Color("구간:N", legend=None, scale=alt.Scale(
        domain=["싼 편 (하위 25%)", "중간", "비싼 편 (상위 25%)"], range=[ZONE_GOOD, ZONE_MID, ZONE_BAD]))
    zone = alt.Chart(zones).mark_rect(cornerRadius=6, height=30).encode(
        x=alt.X("x:Q", scale=scale, axis=axis), x2="x2:Q", color=zcolor,
        tooltip=[alt.Tooltip("구간:N"), alt.Tooltip("x:Q", title="부터", format=",.0f"),
                 alt.Tooltip("x2:Q", title="까지", format=",.0f")])
    zlabel = alt.Chart(zones).mark_text(dy=26, fontSize=11, color=MUTED).encode(
        x=alt.X("mid:Q", scale=scale, axis=axis), text="구간:N")
    ticks = alt.Chart(pd.DataFrame({"price": vals})).mark_tick(thickness=1.4, size=22, color="#55556a",
                                                                opacity=0.45).encode(
        x=alt.X("price:Q", scale=scale, axis=axis), tooltip=[alt.Tooltip("price:Q", title="과거 하루 가격", format=",.0f")])
    now = pd.DataFrame([{"price": current, "label": f"오늘 {current:,}원"}])
    dot = alt.Chart(now).mark_point(filled=True, size=330, color=INDIGO_DARK, stroke="white", strokeWidth=2.5,
                                    opacity=1).encode(x=alt.X("price:Q", scale=scale, axis=axis),
                                                      tooltip=[alt.Tooltip("label:N", title="오늘")])
    lab = alt.Chart(now).mark_text(dy=-26, fontSize=13, fontWeight="bold", color=INDIGO_DARK).encode(
        x=alt.X("price:Q", scale=scale, axis=axis), text="label:N")
    return alt.layer(zone, ticks, zlabel, dot, lab).properties(height=height).configure_view(stroke=None)


def price_chart(h, r, cheap=None, expensive=None, target=None, height=330):
    """인터랙티브 가격 추이: 마우스를 올리면 세로선과 그날 가격, 구간 경계선, 평소 가격대 띠."""
    h = h.copy()
    h["날짜"] = h["date"].dt.strftime("%m/%d")
    h["가격"] = h["price"].map(lambda v: f"{int(v):,}원")
    x = alt.X("date:T", title=None, axis=alt.Axis(format="%m/%d", labelColor=MUTED, grid=False, tickCount=8))
    y_axis = alt.Axis(labelExpr="format(datum.value / 10000, ',.0f') + '만'", labelColor=MUTED,
                      gridColor=GRID, domain=False, tickCount=5)
    yf = lambda f: alt.Y(f, title=None, scale=alt.Scale(zero=False), axis=y_axis)
    y = yf("price:Q")
    hover = alt.selection_point(nearest=True, on="mouseover", fields=["date"], empty=False, clear="mouseout")
    base = alt.Chart(h).encode(x=x)
    layers = []
    if r.get("typical_low") and r.get("typical_high"):
        layers.append(alt.Chart(pd.DataFrame([{"lo": r["typical_low"], "hi": r["typical_high"],
                                               "t": "구글이 본 평소 가격대"}])).mark_rect(
            color=INDIGO, opacity=0.08).encode(y=yf("lo:Q"), y2="hi:Q", tooltip=[
                alt.Tooltip("t:N", title=" "), alt.Tooltip("lo:Q", title="하한", format=","),
                alt.Tooltip("hi:Q", title="상한", format=",")]))
    refs = []
    if cheap:
        refs.append({"y": cheap, "label": f"싼 편 기준 {cheap:,}원 이하", "c": GOOD})
    if expensive:
        refs.append({"y": expensive, "label": f"비싼 편 기준 {expensive:,}원 초과", "c": BAD})
    if target:
        refs.append({"y": target, "label": f"내 목표가 {target:,}원", "c": BLUE})
    if refs:
        rf = pd.DataFrame(refs)
        cscale = alt.Scale(domain=list(rf["label"]), range=list(rf["c"]))
        layers.append(alt.Chart(rf).mark_rule(strokeDash=[5, 4], strokeWidth=1.4).encode(
            y=yf("y:Q"), color=alt.Color("label:N", scale=cscale, legend=None)))
        layers.append(alt.Chart(rf).mark_text(align="left", x=6, dy=-7, fontSize=11, fontWeight="bold").encode(
            y=yf("y:Q"), text="label:N", color=alt.Color("label:N", scale=cscale, legend=None)))
    line = base.mark_line(color=INDIGO, strokeWidth=2.2, interpolate="monotone").encode(y=y)
    pick = base.mark_rule(color="#000", opacity=0, strokeWidth=12).encode(
        tooltip=[alt.Tooltip("날짜:N"), alt.Tooltip("가격:N")]).add_params(hover)
    rule = base.mark_rule(color="#9a9ab0", strokeWidth=1).transform_filter(hover)
    point = base.mark_point(filled=True, size=80, color=INDIGO, stroke="white", strokeWidth=2).encode(
        y=y, opacity=alt.condition(hover, alt.value(1), alt.value(0)))
    text = base.mark_text(align="left", dx=8, dy=-12, fontSize=12, fontWeight="bold", color=INDIGO_DARK).encode(
        y=y, text=alt.condition(hover, alt.Text("가격:N"), alt.value("")))
    last = h.tail(1)
    end = alt.Chart(last).mark_point(filled=True, size=70, color=INDIGO_DARK).encode(x=x, y=y)
    layers += [line, rule, pick, point, text, end]
    return alt.layer(*layers).properties(height=height).configure_view(stroke=None)
