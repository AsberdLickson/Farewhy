"""언제살래(FareWhy) 화면.  실행: streamlit run app.py"""
import os

import altair as alt
import pandas as pd
import streamlit as st

from datetime import date, datetime, timedelta

import destinations as dest
from analyze import CITY, KST, backtest, judge_all, load_data, position_text
from collect import SERP_OUTBOUND, SERP_RETURN
from db import load_env

st.set_page_config(page_title="언제살래 · FareWhy", page_icon="✈️", layout="wide")

# 키: Streamlit Cloud에서는 Secrets, 로컬에서는 .env
try:
    for k in ("SUPABASE_URL", "SUPABASE_KEY"):
        if k in st.secrets:
            os.environ[k] = st.secrets[k]
except Exception:
    pass
load_env()


@st.cache_data(ttl=600, show_spinner="가격 데이터를 불러오는 중…")
def get_data():
    d = load_data()
    return d, judge_all(d), backtest(d)


d, results, (bt, bt_summary) = get_data()
by_route = {r["route"]: r for r in results}

VERDICT_STYLE = {"살 만함": st.success, "지켜보기": st.warning, "기다리기": st.error}
LEVEL_KO = {"low": "낮음", "typical": "보통", "high": "높음"}


def won(x):
    return f"{x:,}원" if isinstance(x, (int, float)) and x == x else "-"


# 헤더 ----------------------------------------------------------------------
st.title("✈️ 언제살래")
st.caption("인천 출발 6개 노선의 항공권을 '지금 살까, 기다릴까'로 판단하고 근거를 보여줍니다.")

TODAY = datetime.now(KST).date()
TRIP_START, TRIP_END = date.fromisoformat(SERP_OUTBOUND), date.fromisoformat(SERP_RETURN)


def holiday_line(items, limit=3):
    if not items:
        return "없음"
    shown = ", ".join(f"{d.month}/{d.day} {ko}" for d, ko, _ in items[:limit])
    return shown + (f" 외 {len(items) - limit}건" if len(items) > limit else "")


def festival_lines(items):
    return [f"{name} ({when}) — {memo}" for _, name, when, memo in items]


# 관심 여행지 (주소에 저장되어 즐겨찾기하면 다음에도 유지) ------------------------
saved = [x for x in st.query_params.get("fav", "").split(",") if x in by_route]
with st.sidebar:
    st.header("⭐ 관심 여행지")
    favs = st.multiselect("앱을 열면 바로 볼 여행지", list(by_route), default=saved,
                          format_func=lambda x: CITY[x])
    st.caption("고른 뒤 이 페이지를 즐겨찾기하면 다음에도 그대로 열려요.")
if favs != saved:
    st.query_params["fav"] = ",".join(favs)

if favs:
    st.subheader("⭐ 내 관심 여행지")
    st.caption(f"여행 일정 {TRIP_START.month}/{TRIP_START.day}~{TRIP_END.month}/{TRIP_END.day} 기준 · "
               "다가오는 일정은 오늘부터 60일")
    cols = st.columns(min(len(favs), 3))
    for i, fr in enumerate(favs):
        b = dest.briefing(fr, TODAY, TRIP_START, TRIP_END)
        jr = by_route[fr]
        with cols[i % len(cols)].container(border=True):
            st.markdown(f"#### {b['city']}")
            st.markdown(f"**{jr['verdict']}** · 왕복 {won(jr.get('current'))}")
            st.markdown(f"🌡️ {b['climate'] or '기후 데이터 없음 (climate.json 필요)'}")
            st.markdown(f"☀️ 낮 길이 {b['daylight']['text']} — {b['daylight']['compare']}")
            st.markdown(f"🎌 여행 기간 앞뒤 현지 공휴일: {holiday_line(b['trip_holidays'])}")
            st.markdown(f"📅 다가오는 현지 공휴일: {holiday_line(b['soon_holidays'])}")
            fests = {f[1]: f for f in b["trip_festivals"] + b["soon_festivals"]}.values()
            for line in festival_lines(list(fests)):
                st.markdown(f"🎉 {line}")
    st.divider()
else:
    st.info("왼쪽 사이드바(모바일은 왼쪽 위 ›)에서 관심 여행지를 고르면 날씨·낮 길이·공휴일·축제를 "
            "앱을 열 때 바로 보여드려요.")

# 전체 요약 ----------------------------------------------------------------
st.subheader("오늘의 판단")
summary = pd.DataFrame([{
    "노선": r["city"],
    "판단": r["verdict"],
    "왕복 현재가": won(r.get("current")),
    "최근 60일 위치": position_text(r.get("pct")),
    "구글 수준": LEVEL_KO.get(r.get("level"), "-"),
    "7일 변화": f"{r['change_7d']:+.1f}%" if r.get("change_7d") is not None else "-",
    "신뢰도": r["confidence"],
} for r in results])
st.dataframe(summary, hide_index=True, width="stretch")
any_r = results[0]
st.caption(f"판단 대상: 왕복 {any_r['outbound']} ~ {any_r['return']} (매일 같은 일정으로 조회) · "
           f"출발까지 {any_r['days_left']}일")

st.divider()

# 노선 상세 ----------------------------------------------------------------
route = st.selectbox("노선 자세히 보기", list(by_route), format_func=lambda x: f"인천 → {CITY[x]}")
r = by_route[route]

left, right = st.columns([1, 2])
with left:
    VERDICT_STYLE.get(r["verdict"], st.info)(f"**{r['verdict']}**  ·  신뢰도 {r['confidence']}")
    c1, c2 = st.columns(2)
    c1.metric("왕복 현재가", won(r.get("current")),
              f"{r['change_7d']:+.1f}% (7일)" if r.get("change_7d") is not None else None,
              delta_color="inverse")
    c2.metric("최근 60일 위치", position_text(r.get("pct")))
    if r.get("oneway_now"):
        chg = r["oneway_change"]
        st.metric("편도 최저가 (12~2월, Travelpayouts)", won(r["oneway_now"]),
                  "변동 없음 (직전 수집)" if abs(chg) < 0.05 else f"{chg:+.1f}% (직전 수집)",
                  delta_color="off" if abs(chg) < 0.05 else "inverse")

    st.markdown("**판단 근거**")
    for line in r["reasons"]:
        st.markdown(f"- {line}")
    if r.get("insight_day"):
        st.caption(f"구글 인사이트 기준일: {r['insight_day']}")

with right:
    h = d["history"][d["history"]["route"] == route].copy()
    if not h.empty:
        h["date"] = pd.to_datetime(h["date"])
        line = alt.Chart(h).mark_line(point=False).encode(
            x=alt.X("date:T", title=None, axis=alt.Axis(format="%m/%d")),
            y=alt.Y("price:Q", title="왕복 가격(원)", scale=alt.Scale(zero=False)),
            tooltip=[alt.Tooltip("date:T", title="날짜", format="%Y-%m-%d"),
                     alt.Tooltip("price:Q", title="가격", format=",")],
        )
        layers = [line]
        if r.get("typical_low") and r.get("typical_high"):
            band = alt.Chart(pd.DataFrame([{
                "lo": r["typical_low"], "hi": r["typical_high"]}])).mark_rect(opacity=0.12).encode(
                y="lo:Q", y2="hi:Q",
                tooltip=[alt.Tooltip("lo:Q", title="평소 가격대 하한", format=","),
                         alt.Tooltip("hi:Q", title="평소 가격대 상한", format=",")])
            layers.insert(0, band)
        if r.get("current"):
            now = alt.Chart(pd.DataFrame([{"y": r["current"]}])).mark_rule(strokeDash=[4, 4]).encode(y="y:Q")
            layers.append(now)
        st.markdown(f"**왕복 가격 추이** ({r['outbound']} ~ {r['return']})")
        st.altair_chart(alt.layer(*layers).properties(height=320), width="stretch")
        st.caption("음영: 구글이 판단한 평소 가격대 · 점선: 현재가")

    ow = d["oneway"][d["oneway"]["route"] == route]
    if len(ow) >= 2:
        st.markdown("**편도 최저가 추이** (수집 회차별, 12~2월 출발 중 최저)")
        st.altair_chart(alt.Chart(ow).mark_line(point=True).encode(
            x=alt.X("run:T", title=None, axis=alt.Axis(format="%m/%d %H시")),
            y=alt.Y("price:Q", title="편도 최저가(원)", scale=alt.Scale(zero=False)),
            tooltip=[alt.Tooltip("run:T", title="수집", format="%m/%d %H:%M"),
                     alt.Tooltip("price:Q", title="가격", format=",")],
        ).properties(height=220), width="stretch")

st.divider()

# 여행지 정보 ----------------------------------------------------------------
st.subheader(f"여행지 정보 · {CITY[route]}")
info_l, info_r = st.columns([1, 1])
with info_l:
    b = dest.briefing(route, TODAY, TRIP_START, TRIP_END)
    st.markdown(f"**여행 기간 ({TRIP_START.month}/{TRIP_START.day}~{TRIP_END.month}/{TRIP_END.day})**")
    st.markdown(f"- 🌡️ {b['climate'] or '기후 데이터 없음 (climate.json 필요)'}")
    st.markdown(f"- ☀️ 낮 길이 {b['daylight']['text']} (서울 {b['daylight']['seoul_text']}) — "
                f"{b['daylight']['compare']}")
    st.markdown(f"- 🎌 여행 기간 앞뒤 현지 공휴일: {holiday_line(b['trip_holidays'], 5)}")
    year_hol = dest.local_holidays(route, TODAY, TODAY + timedelta(days=365))
    if year_hol:
        st.markdown("**앞으로 1년 현지 공휴일**")
        st.dataframe(pd.DataFrame([{"날짜": d_, "공휴일": ko, "원래 이름": en} for d_, ko, en in year_hol]),
                     hide_index=True, width="stretch", height=240)
    fest_all = dest.FESTIVALS.get(route, [])
    if fest_all:
        st.markdown("**주요 축제·행사**")
        for line in festival_lines(fest_all):
            st.markdown(f"- 🎉 {line}")
with info_r:
    months = dest.climate().get(route, {}).get("months", {})
    seoul = dest.climate().get("SEOUL", {}).get("months", {})
    if months:
        rows = []
        for m in range(1, 13):
            c = months.get(str(m))
            if not c:
                continue
            rows += [{"월": m, "구분": f"{CITY[route]} 최고", "기온": c["tmax"]},
                     {"월": m, "구분": f"{CITY[route]} 최저", "기온": c["tmin"]}]
            if seoul.get(str(m)):
                rows.append({"월": m, "구분": "서울 최고", "기온": seoul[str(m)]["tmax"]})
        tdf = pd.DataFrame(rows)
        st.markdown("**월별 평년 기온** (점선: 여행 월)")
        chart = alt.Chart(tdf).mark_line(point=True).encode(
            x=alt.X("월:O", title=None),
            y=alt.Y("기온:Q", title="℃"),
            color=alt.Color("구분:N", legend=alt.Legend(orient="bottom", title=None)),
            strokeDash=alt.condition(alt.datum.구분 == "서울 최고", alt.value([4, 3]), alt.value([1, 0])),
            tooltip=["월", "구분", alt.Tooltip("기온:Q", format=".1f")],
        )
        trip_rule = alt.Chart(pd.DataFrame([{"월": TRIP_START.month}])).mark_rule(strokeDash=[4, 4]).encode(x="월:O")
        st.altair_chart(alt.layer(chart, trip_rule).properties(height=260), width="stretch")
        table = pd.DataFrame([{
            "월": m,
            "최고/최저(℃)": f"{months[str(m)]['tmax']:.0f} / {months[str(m)]['tmin']:.0f}",
            "비 오는 날": f"{months[str(m)]['rain_days']:.0f}일",
            "낮 길이": dest.hm(dest.day_length(dest.DEST[route]['lat'], date(TODAY.year, m, 15))),
        } for m in range(1, 13) if str(m) in months])
        st.dataframe(table, hide_index=True, width="stretch", height=250)
    else:
        st.info("기후 데이터가 아직 없어요. load_climate.py를 한 번 실행해 climate.json을 올려 주세요.")
st.caption("기후: Open-Meteo 과거 날씨(CC BY 4.0) 2016~2025년 평균 · 낮 길이: 위도 기반 계산(매월 15일) · "
           "공휴일: python-holidays · 축제 시기는 해마다 달라질 수 있어 공식 발표를 확인하세요.")

st.divider()

# "왜 변했나" (④단계에서 LLM 설명이 들어갈 자리) -------------------------------
st.subheader(f"왜 이런 판단인가 · {CITY[route]}")
rep = d["reports"]
rep = rep[rep["route"] == route] if not rep.empty else rep
if rep.empty:
    st.info("아직 생성된 설명이 없습니다. 수집 후 explain.py가 실행되면 여기에 표시됩니다.")
else:
    x = rep.iloc[-1]
    with st.container(border=True):
        st.markdown(f"#### {x['headline']}")
        for p in (x["points"] or []):
            st.markdown(f"- {p}")
        if x.get("caution"):
            st.caption(f"※ {x['caution']}")
    if x["source"] == "gemini":
        st.caption(f"AI 설명 ({x['model']}) · {x['day']} 생성 · "
                   "설명 속 숫자가 모두 수집 데이터와 일치하는지 자동 검증을 통과했어요.")
    else:
        why = (" AI 설명이 자동 검증(숫자·판단 일치)을 통과하지 못해 기본 설명을 보여줘요." if x.get("bad_numbers") else "")
        st.caption(f"기본 설명 · {x['day']} 생성.{why}")
    if x["day"] != datetime.now(KST).date():
        st.caption(f"마지막 설명은 {x['day']} 기준이에요. 판단 카드와 날짜가 다를 수 있어요.")
    if x["verdict"] != r["verdict"]:
        st.warning(f"설명 생성 이후 판단이 '{x['verdict']}'에서 '{r['verdict']}'(으)로 바뀌었어요.")

# 백테스트 ------------------------------------------------------------------
with st.expander("판단 규칙은 얼마나 맞았을까? (과거 가격 이력으로 검증)"):
    if bt_summary:
        a, b = st.columns(2)
        if bt_summary["buy_acc"] is not None:
            a.metric(f"'살 만함' 정답률 ({bt_summary['buy_n']}건)", f"{bt_summary['buy_acc']}%",
                     f"{bt_summary['buy_acc'] - bt_summary['baseline_acc']:+.1f}%p vs 항상 지금 사기")
        if bt_summary["wait_acc"] is not None:
            b.metric(f"'기다리기' 정답률 ({bt_summary['wait_n']}건)", f"{bt_summary['wait_acc']}%",
                     f"{bt_summary['wait_acc'] - bt_summary['wait_baseline']:+.1f}%p vs 항상 기다리기")
        st.caption(f"기준선: 항상 지금 사기 {bt_summary['baseline_acc']}% · 항상 기다리기 "
                   f"{bt_summary['wait_baseline']}% · 대상 {bt_summary['days']}일 중 {bt_summary['scored']}건 채점 "
                   "(지켜보기 제외) · 정답 기준: 판단 후 7일 안에 3% 이상 내렸는지")
    else:
        st.write("백테스트할 이력이 아직 부족합니다.")

st.caption("가격은 구글 항공권(SerpApi)과 Travelpayouts 캐시 기준으로, 실제 예약 가격과 다를 수 있습니다. "
           "판단은 참고용이며 가격 하락을 보장하지 않습니다.")
