"""언제살래(FareWhy) 화면.  실행: streamlit run app.py"""
import os

import altair as alt
import pandas as pd
import streamlit as st

from datetime import date, datetime, timedelta

import destinations as dest
import insights
import ui
from analyze import CITY, KST, WINDOW_DAYS, backtest, judge_all, load_data, position_text, track_record
from collect import SERP_OUTBOUND, SERP_RETURN
from db import load_env

HERE = os.path.dirname(os.path.abspath(__file__))
ASSET = lambda name: os.path.join(HERE, "assets", name)
st.set_page_config(page_title="언제살래 · FareWhy",
                   page_icon=ASSET("mark.png") if os.path.exists(ASSET("mark.png")) else "✈️", layout="wide")
st.markdown(ui.CSS, unsafe_allow_html=True)
try:
    if os.path.exists(ASSET("logo.png")):
        try:
            st.logo(ASSET("logo.png"), icon_image=ASSET("mark.png"), size="large")
        except TypeError:                     # size 옵션이 없는 버전
            st.logo(ASSET("logo.png"), icon_image=ASSET("mark.png"))
except Exception:
    pass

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
    return d, judge_all(d), backtest(d), track_record(d)


d, results, (bt, bt_summary), (tr, tr_summary) = get_data()
by_route = {r["route"]: r for r in results}

STALE_HOURS = 36          # 마지막 수집이 이보다 오래되면 '데이터 지연' 표시
VERDICT_STYLE = {"살 만함": st.success, "지켜보기": st.warning, "기다리기": st.error}
LEVEL_KO = {"low": "낮음", "typical": "보통", "high": "높음"}


def won(x):
    return f"{x:,}원" if isinstance(x, (int, float)) and x == x else "-"


# 헤더 ----------------------------------------------------------------------
TODAY = datetime.now(KST).date()
st.markdown('<div id="top" class="fw-anchor"></div>', unsafe_allow_html=True)
st.markdown(ui.header_html(f"{TODAY.month}월 {TODAY.day}일 기준 · 인천 출발 6개 노선"), unsafe_allow_html=True)
toc_main = st.container()          # 본문 위 목차 (내용은 페이지 끝에서 채움: 선택한 노선 이름이 들어가므로)
toc_side = st.sidebar.container()  # 사이드바 목차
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


def render_why(route, r):
    """AI·기본 설명 + 관점별 신뢰도 (판단 '왜'의 본문)."""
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
                limit_words = ("불가", "짧음", "적음", "끊김", "미연결")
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
                first = ["판단 이유", "가격 위치", "최근 흐름", "변화 요인"]

                def show(sec_name, its):
                    st.markdown(f"**{sec_name}** {CONF_CHIP.get(its[0]['confidence'], '')}")
                    for it in its:
                        st.markdown(f"- {ui.soften_causal(it['text'])}")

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

# 오늘의 판단: 노선 카드 6개 ---------------------------------------------------
st.markdown('<div id="today" class="fw-anchor"></div>', unsafe_allow_html=True)
st.markdown('<p class="fw-section">TODAY</p>', unsafe_allow_html=True)
st.subheader("오늘의 판단")
counts = {v: sum(r_["verdict"] == v for r_ in results) for v in ("살 만함", "지켜보기", "기다리기")}
any_r = results[0]
st.markdown(" ".join(f"{verdict_chip(v)} {n}곳" for v, n in counts.items()) +
            f" &nbsp; :gray[왕복 {any_r['outbound'][5:].replace('-', '/')}~{any_r['return'][5:].replace('-', '/')} · "
            f"출발까지 {any_r['days_left']}일]")

# 데이터 최신성 + 판단 적중 기록 한 줄 (피드백 반영: 끊김과 정확도를 첫 화면에서 보이게)
_ins = d["insights"]
_last = _ins["collected_at"].max() if not _ins.empty else None
if _last is not None:
    _hours = (datetime.now(KST) - _last.to_pydatetime()).total_seconds() / 3600
    _when = f"{_last:%m/%d %H:%M} ({_hours:.0f}시간 전)"
    fresh = (f":orange-background[⚠ 데이터 지연] 마지막 가격 수집 {_when} · 수집이 늦어져 판단 신뢰도가 낮을 수 있어요"
             if _hours > STALE_HOURS else f":green-background[● 최신] 마지막 가격 수집 {_when}")
else:
    fresh = ":gray-background[수집 기록 없음]"
if tr_summary and tr_summary.get("채점 수"):
    rec = (f"📊 지금까지 채점된 판단 {tr_summary['채점 수']}건 중 {tr_summary['적중 수']}건 적중"
           f" ({tr_summary['적중률(%)']}%)")
else:
    rec = "📊 판단 적중 기록: 채점할 판단이 쌓이는 중"
st.markdown(f"{fresh} &nbsp;·&nbsp; {rec} &nbsp;"
            f"<a href='#record' target='_self'>기록 보기 ↓</a>", unsafe_allow_html=True)

order = favs + [x for x in by_route if x not in favs]       # 관심 여행지를 앞으로
if "route_sel" not in st.session_state or st.session_state["route_sel"] not in by_route:
    st.session_state["route_sel"] = order[0]


def pick_route(code):
    st.session_state["route_sel"] = code


hist_all = d["history"]
for row_start in range(0, len(order), 3):
    cols = st.columns(3)
    for col, code in zip(cols, order[row_start:row_start + 3]):
        rr = by_route[code]
        spark = list(hist_all[hist_all["route"] == code]["price"])
        pos = position_text(rr.get("pct")).split(" (")[0] if rr.get("pct") is not None else "-"
        with col.container(border=True):
            st.markdown(ui.route_card_html(rr, spark, pos, rr["confidence"], fav=code in favs),
                        unsafe_allow_html=True)
            sel = st.session_state["route_sel"] == code
            st.button("이유 보는 중 ↓" if sel else "왜 그런지 보기", key=f"pick_{code}",
                      type="primary" if sel else "secondary", on_click=pick_route, args=(code,),
                      width="stretch")

with st.expander("6개 노선을 표로 비교하기"):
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
    st.caption(f"판단 대상: 왕복 {any_r['outbound']} ~ {any_r['return']} (매일 같은 일정으로 조회)")

st.divider()

# 선택한 노선: 왜 이런 판단인가 ------------------------------------------------
route = st.selectbox("노선 바꾸기", order, key="route_sel", format_func=lambda x: f"인천 → {CITY[x]}")
r = by_route[route]
h = d["history"][d["history"]["route"] == route].copy()
if not h.empty:
    h["date"] = pd.to_datetime(h["date"])
past = [int(v) for dd, v in zip(h["date"].dt.date, h["price"])
        if r.get("insight_day") is None or dd < r["insight_day"]][-WINDOW_DAYS:] if not h.empty else []
cheap_cut, exp_cut = ui.zone_cuts(past)

st.markdown('<div id="why" class="fw-anchor"></div>', unsafe_allow_html=True)
st.markdown('<p class="fw-section">WHY</p>', unsafe_allow_html=True)
st.subheader(f"왜 '{r['verdict']}'일까? · 인천 → {CITY[route]}")
why_col, side_col = st.columns([3, 2], gap="large")

with side_col:
    VERDICT_STYLE.get(r["verdict"], st.info)(f"**{ui.VERDICT_ICON.get(r['verdict'], r['verdict'])}**"
                                              f"  ·  판단 신뢰도 {r['confidence']}")
    c1, c2 = st.columns(2)
    c1.metric("왕복 현재가", won(r.get("current")),
              f"{r['change_7d']:+.1f}% (7일)" if r.get("change_7d") is not None else None,
              delta_color="inverse")
    pos = position_text(r.get("pct"))
    c2.metric(f"60일 위치 · {pos.split('(')[-1].rstrip(')') if '(' in pos else ''}", pos.split(" (")[0])
    st.markdown('<div id="criteria" class="fw-anchor"></div>', unsafe_allow_html=True)
    st.markdown(ui.criteria_html(r["outbound"], r["return"]), unsafe_allow_html=True)

    if past and r.get("current") and cheap_cut:
        st.markdown('<div id="position" class="fw-anchor"></div>', unsafe_allow_html=True)
        st.markdown("**오늘 가격은 최근 60일 중 어디쯤?**")
        try:
            st.altair_chart(ui.position_gauge(past, r["current"], cheap_cut, exp_cut), width="stretch")
        except Exception:
            st.markdown(ui.mini_gauge_svg(r.get("pct")), unsafe_allow_html=True)
        st.caption("눈금 하나 = 과거 하루의 가격 · 초록 구간에 있으면 '살 만함', "
                   "빨강 구간이면서 구글도 '높음'이면 '기다리기'예요.")

        # 목표가: 예측이 아니라 '과거에 이 가격 이하였던 날이 얼마나 있었나'만 보여줍니다
        st.markdown('<div id="target" class="fw-anchor"></div>', unsafe_allow_html=True)
        st.markdown("**내 목표가로 확인하기**")
        lo_, hi_ = min(past), max(past)
        step = 5000 if hi_ - lo_ > 50000 else 1000
        lo_s, hi_s = lo_ // step * step, -(-hi_ // step) * step
        hi_s = max(hi_s, lo_s + step)
        target = st.slider("이 가격 이하면 살래요", min_value=int(lo_s), max_value=int(hi_s),
                           value=int(min(max(r["current"] // step * step, lo_s), hi_s)), step=step,
                           key=f"target_{route}", label_visibility="collapsed")
        under = [v for v in past if v <= target]
        last_day = next((dd for dd, v in zip(reversed(list(h["date"].dt.date)), reversed(list(h["price"])))
                         if v <= target), None)
        st.markdown(f"목표가 **{target:,}원** 이하였던 날: 최근 {len(past)}일 중 **{len(under)}일 "
                    f"({round(len(under) / len(past) * 100)}%)**" +
                    (f" · 마지막은 **{last_day.month}/{last_day.day}**" if last_day else " · 이 기간엔 없었어요"))
        st.caption("과거 기록을 센 것이지, 앞으로 이 가격이 온다는 예측은 아니에요.")
    else:
        target = None
        st.markdown(ui.mini_gauge_svg(r.get("pct")), unsafe_allow_html=True)

    with st.expander("판단 규칙과 근거 원문"):
        for line in r["reasons"]:
            st.markdown(f"- {line}")
        if r.get("insight_day"):
            st.caption(f"구글 인사이트 기준일: {r['insight_day']}")

with why_col:
    render_why(route, r)

# 왜 가격이 이렇게 움직였을까: 요인 점검표 (AI 없이 코드가 계산 — 항상 같은 기준) ----------------
st.markdown('<div id="factors" class="fw-anchor"></div>', unsafe_allow_html=True)
st.markdown(f"#### 🔎 왜 가격이 이렇게 움직였을까? · {CITY[route]}")
try:
    factors = insights.factor_checklist(d, r, results, TODAY) if r.get("current") else []
except Exception as e:                      # 점검표가 실패해도 나머지 화면은 보이게
    factors = []
    st.caption(f"요인 점검표를 만들지 못했어요 ({type(e).__name__})")
if factors:
    st.markdown(ui.factor_table_html(factors), unsafe_allow_html=True)
    st.caption("원인을 단정하지 않고, 요인마다 근거가 어느 수준인지 함께 보여줘요. "
               "'같은 시기 관찰'은 같은 때 일어났다는 뜻이지 그것 때문이라는 뜻이 아니에요. "
               "유류할증료 출처: 대한항공 국제선 유류할증료 공지(발권일 기준).")

# 가격 추이 (인터랙티브) ---------------------------------------------------------
st.markdown('<div id="chart" class="fw-anchor"></div>', unsafe_allow_html=True)
st.markdown("**왕복 가격 추이** " + f":gray[({r['outbound']} ~ {r['return']} 일정, 매일 같은 일정으로 조회)]")
if not h.empty:
    span = st.radio("기간", ["30일", "60일", "전체"], index=1, horizontal=True, key="span",
                    label_visibility="collapsed")
    hv = h if span == "전체" else h[h["date"] >= h["date"].max() - pd.Timedelta(days=int(span[:-1]))]
    try:
        st.altair_chart(ui.price_chart(hv, r, cheap_cut, exp_cut, target), width="stretch")
    except Exception:
        st.line_chart(hv.set_index("date")["price"])
    st.caption("그래프 위에 마우스(모바일은 손가락)를 올리면 그날 가격이 보여요 · 옅은 띠: 구글이 본 평소 가격대 · "
               "초록·빨강 점선: 판단 구간 경계 · 파란 점선: 내 목표가")

ow = d["oneway"][d["oneway"]["route"] == route]
if len(ow) >= 2:
    with st.expander("편도 최저가 추이 보기 (Travelpayouts, 12~2월 출발 중 최저)"):
        if r.get("oneway_now"):
            chg = r["oneway_change"]
            st.metric("편도 최저가", won(r["oneway_now"]),
                      "변동 없음 (직전 수집)" if abs(chg) < 0.05 else f"{chg:+.1f}% (직전 수집)",
                      delta_color="off" if abs(chg) < 0.05 else "inverse")
        st.altair_chart(alt.Chart(ow).mark_line(point=True, color=ui.INDIGO).encode(
            x=alt.X("run:T", title=None, axis=alt.Axis(format="%m/%d %H시")),
            y=alt.Y("price:Q", title="편도 최저가(원)", scale=alt.Scale(zero=False)),
            tooltip=[alt.Tooltip("run:T", title="수집", format="%m/%d %H:%M"),
                     alt.Tooltip("price:Q", title="가격", format=",")],
        ).properties(height=220), width="stretch")

st.divider()

if favs:
    st.markdown('<div id="mytrips" class="fw-anchor"></div>', unsafe_allow_html=True)
    st.markdown('<p class="fw-section">MY TRIPS</p>', unsafe_allow_html=True)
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

# 여행지 정보 ----------------------------------------------------------------
st.markdown('<div id="travel" class="fw-anchor"></div>', unsafe_allow_html=True)
st.markdown('<p class="fw-section">TRAVEL</p>', unsafe_allow_html=True)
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

# 실제 판단 기록 (적중 기록) + 백테스트 ------------------------------------------
st.markdown('<div id="record" class="fw-anchor"></div><div id="backtest" class="fw-anchor"></div>',
            unsafe_allow_html=True)
st.markdown('<p class="fw-section">TRACK RECORD</p>', unsafe_allow_html=True)
st.subheader("실제 판단 기록: 언제살래의 판단은 맞았을까?")
st.caption("그날 화면에 나간 판단을, 이후 7일 동안의 실제 가격(구글 항공권 가격 이력)과 대조해 채점합니다. "
           "7일 안에 3% 넘게 내렸으면 '기다리기'가, 아니면 '살 만함'이 맞은 것으로 봅니다. "
           "언제살래는 가격을 예측하지 않으므로, 예측 오차 대신 판단의 적중 여부와 그 금액을 공개합니다.")
if not tr_summary:
    st.info("아직 채점할 판단이 없습니다. 판단 후 7일이 지나면 여기에 쌓입니다.")
else:
    s_ = tr_summary
    c1, c2, c3, c4 = st.columns(4)
    if s_["살 만함 적중률(%)"] is not None:
        c1.metric(f"'살 만함' 적중률 ({s_['살 만함 수']}건)", f"{s_['살 만함 적중률(%)']}%",
                  f"{s_['살 만함 적중률(%)'] - s_['기준선: 항상 지금 사기(%)']:+.1f}%p vs 항상 지금 사기")
    else:
        c1.metric("'살 만함' 적중률", "-", "채점된 건 없음", delta_color="off")
    if s_["기다리기 적중률(%)"] is not None:
        c2.metric(f"'기다리기' 적중률 ({s_['기다리기 수']}건)", f"{s_['기다리기 적중률(%)']}%",
                  f"{s_['기다리기 적중률(%)'] - s_['기준선: 항상 기다리기(%)']:+.1f}%p vs 항상 기다리기")
    else:
        c2.metric("'기다리기' 적중률", "-", "채점된 건 없음", delta_color="off")
    c3.metric("'살 만함' 뒤 평균 놓친 금액", won(s_["살 만함 평균 놓친 금액(원)"]),
              help="살 만함이라고 한 날, 이후 7일 안의 최저가가 그날보다 평균 얼마나 낮았나 (오르기만 했으면 0원)")
    c4.metric("'기다리기' 뒤 평균 아낀 금액", won(s_["기다리기 평균 아낀 금액(원)"]),
              help="기다리기라고 한 날, 이후 7일 안의 최저가가 그날보다 평균 얼마나 낮았나")
    st.caption(f"기간 {s_['기간']} · 판단 {s_['판단 수']}건 중 채점 {s_['채점 수']}건 "
               f"(지켜보기 {s_['지켜보기 수']}건은 채점 안 함, 아직 7일이 안 지난 {s_['채점 대기 수']}건은 채점 대기) · "
               f"같은 기간 기준선: 항상 지금 사기 {s_['기준선: 항상 지금 사기(%)']}%, 항상 기다리기 {s_['기준선: 항상 기다리기(%)']}% · "
               f"전체 평균 이후 7일 하락폭 {won(s_['전체 평균 이후 7일 하락폭(원)'])}")
    if s_["채점 수"] < 30:
        st.warning(f"채점된 판단이 {s_['채점 수']}건뿐이라 적중률은 참고용입니다. 기록이 쌓일수록 정확해집니다.", icon="ℹ️")
    with st.expander(f"날짜별 판단과 실제 결과 보기 ({len(tr)}건, 최근 순)"):
        view = pd.DataFrame({
            "날짜": [f"{x.month}/{x.day}" for x in tr["day"]],
            "노선": tr["city"],
            "판단": [ui.VERDICT_ICON.get(v, v) for v in tr["verdict"]],
            "그날 가격": [won(x) if pd.notna(x) else "-" for x in tr["price"]],
            "이후 7일 최저": [won(int(x)) if pd.notna(x) else "-" for x in tr["min_after"]],
            "차이": [won(int(x)) if pd.notna(x) else "-" for x in tr["gap"]],
            "결과": tr["status"],
        })
        st.dataframe(view, hide_index=True, width="stretch")

with st.expander("수집 운영 기록 (데이터가 빠짐없이 쌓이고 있나)"):
    runs = d.get("runs", pd.DataFrame())
    if runs is None or runs.empty:
        st.caption("수집 기록 테이블(collect_runs)이 아직 없거나 비어 있습니다. 다음 수집부터 쌓입니다.")
    else:
        recent = runs[runs["started_at"] >= datetime.now(KST) - timedelta(days=30)]
        jobs = recent[recent["source"] != "감시"]
        ok = (jobs["status"] == "성공").mean() * 100 if len(jobs) else None
        m1, m2, m3 = st.columns(3)
        m1.metric("최근 30일 소스별 수집 성공률", f"{ok:.0f}%" if ok is not None else "-")
        m2.metric("실패", f"{int((jobs['status'] == '실패').sum())}건")
        m3.metric("예약 누락 경고", f"{int((recent['status'] == '경고').sum())}건")
        st.dataframe(pd.DataFrame({
            "시작": [f"{x:%m/%d %H:%M}" for x in runs["started_at"]],
            "모드": runs["mode"], "실행": runs["trigger"], "소스": runs["source"],
            "결과": runs["status"], "저장 행": runs["rows"], "이유": runs["error"].fillna(""),
        }).head(60), hide_index=True, width="stretch")
    st.caption("수집은 GitHub Actions가 하루 2번(09:23 전체, 21:23 가격만) 실행합니다. "
               "구글 가격 이력은 매번 60일치를 받아 덮어쓰므로 하루 빠져도 다음 수집에서 채워지지만, "
               "그날의 구글 가격 수준은 다시 받을 수 없어 빈 날로 남습니다.")

with st.expander("참고: 과거 가격 이력에 규칙을 다시 적용한 모의 검증 (백테스트)"):
    st.caption("위의 실제 기록과 달리, 서비스를 시작하기 전 기간까지 포함해 '그날 이 규칙대로 판단했다면'을 계산한 값입니다. "
               "과거 날짜별 구글 가격 수준이 없어 60일 위치와 남은 일수만 씁니다.")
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

# 목차 (맨 위 칩 · 사이드바 목록 · 오른쪽 아래 '맨 위로') -----------------------------
toc = [("today", "📋", "오늘의 판단", "6개 노선 카드"),
       ("why", "💡", f"왜 '{r['verdict']}'일까?", f"{CITY[route]} · AI 설명과 신뢰도"),
       ("criteria", "📏", "판단 기준과 한계", "일반석·최저가 기준, 맞지 않는 경우"),
       ("factors", "🔎", "가격 변화 요인", "시장 공통·특가·유류할증료·시즌·환율")]
if past and r.get("current") and cheap_cut:
    toc += [("position", "📍", "60일 중 위치", "오늘 가격이 싼 편인지"),
            ("target", "🎯", "내 목표가", "그 가격 이하였던 날")]
toc += [("chart", "📈", "가격 추이", "마우스로 날짜별 가격")]
if favs:
    toc += [("mytrips", "⭐", "내 관심 여행지", ", ".join(CITY[f] for f in favs))]
toc += [("travel", "🌤️", "여행지 정보", f"{CITY[route]} 날씨·낮 길이·공휴일"),
        ("record", "✅", "실제 판단 기록", "판단이 실제로 맞았나")]
with toc_main:
    st.markdown(ui.toc_chips_html(toc), unsafe_allow_html=True)
with toc_side:
    st.markdown(ui.toc_list_html(toc), unsafe_allow_html=True)
    st.divider()
st.markdown(ui.TO_TOP_HTML, unsafe_allow_html=True)
