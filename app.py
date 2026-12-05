"""언제살래(FareWhy) 화면.  실행: streamlit run app.py"""
import os

import altair as alt
import pandas as pd
import streamlit as st

from datetime import date, datetime, timedelta

import destinations as dest
import ui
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
CHIP = {"살 만함": "green", "지켜보기": "orange", "기다리기": "red"}


def verdict_chip(v):
    return f":{CHIP.get(v, 'gray')}-background[**{ui.VERDICT_ICON.get(v, v)}**]"


def change_md(chg):
    t = ui.change_text(chg)
    if chg is None or abs(chg) < ui.FLAT:
        return f":gray[{t}]"
    return f":{'red' if chg > 0 else 'green'}[**{t}**]"


def climate_metrics(route, month, d_):
    c = dest.month_climate(route, month)
    dl = dest.daylight_summary(route, d_)
    m1, m2, m3 = st.columns(3)
    with m1:
        st.metric(f"{month}월 평균 최고/최저", f"{c['tmax']:.0f}° / {c['tmin']:.0f}°" if c else "-")
        st.caption("낮 최고 / 아침 최저 기온")
    with m2:
        st.metric("비 오는 날", f"{c['rain_days']:.0f}일" if c else "-")
        if c:
            st.caption(f"한 달 강수량 {c['precip']:.0f}mm")
    with m3:
        st.metric("일출 → 일몰", f"{dl['sunrise']} → {dl['sunset']}")
        st.caption(f"낮 {dl['text']} · {dl['compare']}")


def event_chips(trip_hol, soon_hol, fests):
    chips = [f":red-background[🎌 {d_.month}/{d_.day} {ko} · 여행 중]" for d_, ko, _ in trip_hol]
    chips += [f":orange-background[📅 {d_.month}/{d_.day} {ko}]" for d_, ko, _ in soon_hol
              if all(d_ != t[0] for t in trip_hol)][:4]
    chips += [f":violet-background[🎉 {name} · {when}]" for _, name, when, _ in fests]
    if chips:
        st.markdown(" ".join(chips))
    for _, name, _, memo in fests:
        st.caption(f"🎉 {name}: {memo}")


saved = [x for x in st.query_params.get("fav", "").split(",") if x in by_route]
with st.sidebar:
    st.header("⭐ 관심 여행지")
    favs = st.multiselect("앱을 열면 바로 볼 여행지", list(by_route), default=saved,
                          format_func=lambda x: CITY[x])
    st.caption("고른 뒤 이 페이지를 즐겨찾기하면 다음에도 그대로 열려요.")
    st.markdown("**색 읽는 법**")
    st.markdown(":green-background[✅ 살 만함] :orange-background[👀 지켜보기] :red-background[⏳ 기다리기]")
    st.markdown(":green[**▼ 가격 내림**] · :red[**▲ 가격 오름**] · :gray[– 변화 1% 미만]")
    st.markdown(":red-background[🎌 여행 중 공휴일] :orange-background[📅 다가오는 공휴일] "
                ":violet-background[🎉 축제]")
if favs != saved:
    st.query_params["fav"] = ",".join(favs)

if favs:
    st.subheader("⭐ 내 관심 여행지")
    st.caption(f"여행 일정 {TRIP_START.month}/{TRIP_START.day}~{TRIP_END.month}/{TRIP_END.day} 기준 · "
               "다가오는 공휴일은 오늘부터 60일")
    cols = st.columns(min(len(favs), 3))
    for i, fr in enumerate(favs):
        b = dest.briefing(fr, TODAY, TRIP_START, TRIP_END)
        jr = by_route[fr]
        with cols[i % len(cols)].container(border=True):
            st.markdown(f"#### {b['city']}")
            st.markdown(f"{verdict_chip(jr['verdict'])} &nbsp; 왕복 **{won(jr.get('current'))}** "
                        f"&nbsp; 7일 {change_md(jr.get('change_7d'))}")
            climate_metrics(fr, TRIP_START.month, TRIP_START)
            band = ui.climate_band(fr, TRIP_START.month, height=140, compact=True)
            if band is not None:
                st.altair_chart(band, width="stretch")
            st.altair_chart(ui.trip_strip(fr, TRIP_START, TRIP_END), width="stretch")
            fests = list({f[1]: f for f in b["trip_festivals"] + b["soon_festivals"]}.values())
            event_chips(b["trip_holidays"], b["soon_holidays"], fests)
    st.divider()
else:
    st.info("왼쪽 사이드바(모바일은 왼쪽 위 ›)에서 관심 여행지를 고르면 날씨·낮 길이·공휴일·축제를 "
            "앱을 열 때 바로 보여드려요.")

# 전체 요약 ----------------------------------------------------------------
st.subheader("오늘의 판단")
counts = {v: sum(r_["verdict"] == v for r_ in results) for v in ("살 만함", "지켜보기", "기다리기")}
st.markdown(" ".join(f"{verdict_chip(v)} {n}곳" for v, n in counts.items()))
summary = pd.DataFrame([{
    "노선": r_["city"],
    "판단": ui.VERDICT_ICON.get(r_["verdict"], r_["verdict"]),
    "왕복 현재가": won(r_.get("current")),
    "7일 변화": ui.change_text(r_.get("change_7d")),
    "최근 60일 위치": position_text(r_.get("pct")),
    "구글 수준": LEVEL_KO.get(r_.get("level"), "-"),
    "신뢰도": r_["confidence"],
} for r_ in results])
st.dataframe(ui.style_summary(summary), hide_index=True, width="stretch")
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
    pos = position_text(r.get("pct"))
    c2.metric(f"최근 60일 위치 · {pos.split('(')[-1].rstrip(')') if '(' in pos else ''}", pos.split(" (")[0])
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
b = dest.briefing(route, TODAY, TRIP_START, TRIP_END)
info_l, info_r = st.columns([1, 1])
with info_l:
    st.markdown(f"**여행 기간 {TRIP_START.month}/{TRIP_START.day}~{TRIP_END.month}/{TRIP_END.day}**")
    climate_metrics(route, TRIP_START.month, TRIP_START)
    st.altair_chart(ui.trip_strip(route, TRIP_START, TRIP_END), width="stretch")
    st.caption("파란 칸: 여행일 · 주황 테두리: 현지 공휴일")
    event_chips(b["trip_holidays"], b["soon_holidays"],
                list({f[1]: f for f in b["trip_festivals"] + b["soon_festivals"]}.values()))
with info_r:
    t1, t2, t3 = st.tabs(["🌡️ 기온", "☔ 비", "☀️ 낮 길이"])
    with t1:
        band = ui.climate_band(route, TRIP_START.month, height=230)
        if band is not None:
            st.altair_chart(band, width="stretch")
            st.caption("위쪽 선: 한 달 평균 최고기온(낮) · 아래쪽 선: 평균 최저기온(아침) · 사이의 띠: 하루 기온 변화 폭 · 회색 점선: 서울 최고기온 · 점과 숫자: 여행 월")
        else:
            st.info("기후 데이터가 아직 없어요. load_climate.py로 climate.json을 만들어 올려 주세요.")
    with t2:
        rb = ui.rain_bars(route, TRIP_START.month)
        if rb is not None:
            st.altair_chart(rb, width="stretch")
            st.caption("진한 막대: 여행 월 · 비 오는 날 = 하루 1mm 이상")
    with t3:
        st.altair_chart(ui.daylight_line(route, TRIP_START.month), width="stretch")
        st.caption("노란 띠: 해가 떠 있는 시간(일출~일몰, 현지 시각) · 회색 점선: 서울의 일출·일몰 · 매월 15일 기준")

tl = ui.year_timeline(route, TODAY)
if tl is not None:
    st.markdown("**앞으로 1년 · 현지 공휴일과 축제**")
    st.altair_chart(tl, width="stretch")
    st.caption("◆ 주황: 현지 공휴일 (마우스를 올리면 이름) · 보라 띠: 축제·행사 시기")
year_hol = dest.local_holidays(route, TODAY, TODAY + timedelta(days=365))
if year_hol:
    with st.expander("현지 공휴일 목록 보기"):
        st.dataframe(pd.DataFrame([{"날짜": d_, "공휴일": ko, "원래 이름": en} for d_, ko, en in year_hol]),
                     hide_index=True, width="stretch")
st.caption("기후: Open-Meteo 과거 날씨(CC BY 4.0) 2016~2025년 평균 · 낮 길이: 위도 기반 계산 · "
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
    pts = x["points"]
    CONF_CHIP = {"높음": ":green-background[신뢰 높음]", "보통": ":orange-background[신뢰 보통]",
                 "낮음": ":gray-background[신뢰 낮음]"}
    with st.container(border=True):
        st.markdown(f"#### {x['headline']}")
        if isinstance(pts, dict):                     # 관점별 설명 (새 형식)
            items, overall, why = pts.get("items", []), pts.get("overall"), pts.get("why", [])
            st.markdown(f"**설명 종합 신뢰도** {CONF_CHIP.get(overall, overall)}")
            limit_words = ("불가", "짧음", "적음", "끊김")
            good = [w for w in why if not any(k in w for k in limit_words)]
            bad = [w for w in why if any(k in w for k in limit_words)]
            st.caption("신뢰도는 AI가 아니라 데이터 양·신선도·검증 표본 수로 코드가 계산해요.")
            if good:
                st.markdown(":green[✔ 믿을 수 있는 근거] — " + " · ".join(good))
            if bad:
                st.markdown(":orange[⚠ 이 설명의 한계] — " + " · ".join(bad))
            groups = {}
            for it in items:
                groups.setdefault(it["section"], []).append(it)
            first = ["판단 이유", "가격 위치", "최근 흐름"]

            def show(sec_name, its):
                st.markdown(f"**{sec_name}** {CONF_CHIP.get(its[0]['confidence'], '')}")
                for it in its:
                    st.markdown(f"- {it['text']}")

            for k in first:
                if k in groups:
                    show(k, groups[k])
            rest = [k for k in groups if k not in first]
            if rest:
                with st.expander("더 자세한 이유 보기 (" + " · ".join(rest) + ")"):
                    for k in rest:
                        show(k, groups[k])
        else:                                         # 예전 형식
            for p_ in (pts or []):
                st.markdown(f"- {p_}")
        if x.get("caution"):
            st.caption(f"※ {x['caution']}")
    if x["source"] == "gemini":
        st.caption(f"AI 설명 ({x['model']}) · {x['day']} 생성 · "
                   "설명 속 숫자가 모두 수집 데이터와 일치하는지 자동 검증을 통과했어요.")
    else:
        why = (" AI 설명이 자동 검증(숫자·판단 일치)을 통과하지 못해 기본 설명을 보여줘요." if x.get("bad_numbers")
               else " AI 서버가 응답하지 않아 기본 설명을 보여줘요." if str(x.get("raw") or "").startswith("오류:") else "")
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
