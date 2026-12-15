"""운영 현황 점검: 판단 기록과 수집 공백을 확인합니다. 읽기만 하고 아무것도 바꾸지 않습니다.

    py status.py

출력
  1. reports(서비스가 실제로 낸 판단) 기간과 건수, 판단별 건수
  2. 판단 적중 기록: 지금 채점 가능한 건수와 결과 (analyze.track_record와 같은 계산)
  3. 수집 공백: 구글 인사이트(price_insights)가 하루도 없었던 날짜
  4. 편도 캐시(prices) 수집 일수, 가격 이력(price_history) 마지막 날짜
이 출력을 그대로 붙여 넣어 주시면 문서와 화면 문구에 반영합니다.
"""
from datetime import datetime, timedelta

from analyze import CITY, KST, ROUTES, load_data, track_record
from db import load_env


def date_gaps(days, start, end):
    """start~end 사이에서 days에 없는 날짜 목록."""
    have = set(days)
    out, d = [], start
    while d <= end:
        if d not in have:
            out.append(d)
        d += timedelta(days=1)
    return out


def main():
    load_env()
    today = datetime.now(KST).date()
    d = load_data()
    # 오늘 전체 수집(09:23 예약)이 아직 없으면 오늘은 공백으로 세지 않습니다.
    ins_days = set(d["insights"]["day"]) if not d["insights"].empty else set()
    until = today if today in ins_days else today - timedelta(days=1)
    print(f"점검 시각 {datetime.now(KST):%Y-%m-%d %H:%M} KST\n")

    # 1. 판단 기록 ------------------------------------------------------------
    rep = d["reports"]
    print("[1] 서비스가 낸 판단 (reports)")
    if rep.empty:
        print("  reports가 비어 있습니다.")
    else:
        print(f"  기간 {rep['day'].min()} ~ {rep['day'].max()} · 총 {len(rep)}건")
        for r in ROUTES:
            g = rep[rep["route"] == r["route"]]
            vc = g["verdict"].value_counts().to_dict()
            print(f"  {CITY[r['route']]:<5} {len(g):>3}건  " +
                  " · ".join(f"{k} {v}" for k, v in vc.items()))
        gaps = date_gaps(rep["day"].unique(), rep["day"].min(), until)
        print(f"  판단이 하나도 없는 날: {len(gaps)}일 " + (", ".join(map(str, gaps)) if gaps else ""))

    # 2. 판단 적중 기록 -------------------------------------------------------
    print("\n[2] 판단 적중 기록 (판단 후 7일 안에 3% 넘게 내렸는가)")
    tr, s = track_record(d)
    if not s:
        print("  채점할 판단이 아직 없습니다.")
    else:
        for k, v in s.items():
            print(f"  {k}: {v}")

    # 3. 수집 공백 ------------------------------------------------------------
    ins = d["insights"]
    print("\n[3] 구글 인사이트 수집 (price_insights)")
    if ins.empty:
        print("  비어 있습니다.")
    else:
        first = ins["day"].min()
        print(f"  기간 {first} ~ {ins['day'].max()} · {ins['day'].nunique()}일")
        # 날짜로 세면 늦은 실행이 자정을 넘길 때 공백처럼 보이므로, 수집 사이 간격도 함께 봅니다.
        times = sorted(ins["collected_at"].dt.floor("h").unique())
        gaps_h = [(b - a).total_seconds() / 3600 for a, b in zip(times, times[1:])]
        if gaps_h:
            print(f"  전체 수집 간격: 최대 {max(gaps_h):.0f}시간 · 36시간 넘은 간격 "
                  f"{sum(g > 36 for g in gaps_h)}번 (날짜 공백은 실행 지연으로 생긴 것일 수 있음)")
            for t0, t1, g in zip(times, times[1:], gaps_h):
                if g > 36:
                    print(f"    · {t0:%m/%d %H}시 → {t1:%m/%d %H}시 ({g:.0f}시간)")
        for r in ROUTES:
            days = ins[ins["route"] == r["route"]]["day"].unique()
            gaps = date_gaps(days, first, until)
            print(f"  {CITY[r['route']]:<5} 수집 {len(days)}일 · 공백 {len(gaps)}일 " +
                  (", ".join(f"{g.month}/{g.day}" for g in gaps) if gaps else ""))

    # 4. 기타 -----------------------------------------------------------------
    p = d["prices_raw"]
    print("\n[4] 기타")
    if not p.empty:
        pdays = p["collected_at"].dt.date
        print(f"  편도 캐시(prices) {pdays.min()} ~ {pdays.max()} · {pdays.nunique()}일 · "
              f"실행 {p['run'].nunique()}회")
    h = d["history"]
    if not h.empty:
        print(f"  가격 이력(price_history) {h['date'].min()} ~ {h['date'].max()}")
    try:
        from analyze import _fetch
        runs = _fetch("collect_runs")
        print(f"  수집 기록(collect_runs) {len(runs)}행")
    except Exception:
        print("  수집 기록(collect_runs) 테이블 없음 (작업 2에서 추가 예정)")


if __name__ == "__main__":
    main()
