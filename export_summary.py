"""화면(app.py)에 나오는 수치를 같은 코드로 뽑아 '집계표'로 저장합니다.

    py export_summary.py

결과
  - summary_routes.csv  : 노선별 화면 수치 (카드 · '왜' 섹션 · 위치 막대)
  - summary_overall.csv : 전체 집계 (판단별 노선 수, 백테스트, 실제 판단 적중 기록)
  - track_record.csv    : 날짜별 실제 판단과 이후 7일 결과 (화면의 '실제 판단 기록' 표)
  - 화면에도 같은 표를 출력합니다. 이 출력을 그대로 보내 주시면 문서에 옮깁니다.

app.py와 같은 함수(judge_all, backtest, zone_cuts, factor_checklist)를 쓰므로
문서의 집계표와 대시보드 수치가 어긋나지 않습니다.
"""
from datetime import datetime

import pandas as pd

import insights
import ui
from analyze import CITY, KST, WINDOW_DAYS, backtest, judge_all, load_data, position_text, track_record
from db import load_env

LEVEL_KO = {"low": "낮음", "typical": "보통", "high": "높음"}


def main():
    load_env()                      # .env의 SUPABASE_URL·KEY를 읽음 (explain.py와 같은 방식)
    today = datetime.now(KST).date()
    d = load_data()
    results = judge_all(d)
    bt, s = backtest(d)
    tr, ts = track_record(d)

    rows = []
    for r in results:
        if "current" not in r:
            rows.append({"노선": CITY[r["route"]], "판단": "데이터 없음"})
            continue
        h = d["history"][d["history"]["route"] == r["route"]]
        past = [int(v) for dd, v in zip(h["date"], h["price"])
                if r.get("insight_day") is None or dd < r["insight_day"]][-WINDOW_DAYS:]
        cheap, expensive = ui.zone_cuts(past)
        factors = insights.factor_checklist(d, r, results, today)
        fuel = next((f["근거"] for f in factors if f["요인"] == "유류할증료"), "-")
        rows.append({
            "노선": CITY[r["route"]],
            "판단": r["verdict"],
            "판단 신뢰도": r["confidence"],
            "왕복 현재가(원)": r["current"],
            "7일 변화(%)": r.get("change_7d"),
            "60일 위치": position_text(r.get("pct")),
            "60일 표본(일)": len(past),
            "60일 최저(원)": min(past) if past else None,
            "60일 최고(원)": max(past) if past else None,
            "싼 편 기준(원 이하)": cheap,
            "비싼 편 기준(원 초과)": expensive,
            "구글 수준": LEVEL_KO.get(r.get("level"), "-"),
            "구글 평소 가격대(원)": f"{r['typical_low']:,}~{r['typical_high']:,}" if r.get("typical_low") else "-",
            "구글 인사이트 기준일": str(r.get("insight_day") or "-"),
            "출발까지(일)": r["days_left"],
            "유류할증료 근거 수준": fuel,
        })
    routes = pd.DataFrame(rows)

    counts = routes["판단"].value_counts().to_dict()
    overall = pd.DataFrame([
        {"항목": "기준일", "값": str(today)},
        {"항목": "판단 대상 일정", "값": f"{results[0]['outbound']} ~ {results[0]['return']}"},
        {"항목": "살 만함 노선 수", "값": counts.get("살 만함", 0)},
        {"항목": "지켜보기 노선 수", "값": counts.get("지켜보기", 0)},
        {"항목": "기다리기 노선 수", "값": counts.get("기다리기", 0)},
        {"항목": "백테스트 전체 일수", "값": s.get("days")},
        {"항목": "백테스트 채점 건수", "값": s.get("scored")},
        {"항목": "살 만함 건수 / 정답률(%)", "값": f"{s.get('buy_n')} / {s.get('buy_acc')}"},
        {"항목": "기준선: 항상 지금 사기 정답률(%)", "값": s.get("baseline_acc")},
        {"항목": "기다리기 건수 / 정답률(%)", "값": f"{s.get('wait_n')} / {s.get('wait_acc')}"},
        {"항목": "기준선: 항상 기다리기 정답률(%)", "값": s.get("wait_baseline")},
    ] + [{"항목": f"[실제 기록] {k}", "값": v} for k, v in ts.items()])

    routes.to_csv("summary_routes.csv", index=False, encoding="utf-8-sig")
    overall.to_csv("summary_overall.csv", index=False, encoding="utf-8-sig")
    if not tr.empty:
        tr.rename(columns={"day": "날짜", "city": "노선", "verdict": "판단", "price": "그날 가격(원)",
                           "min_after": "이후 7일 최저(원)", "gap": "차이(원)", "status": "결과"}) \
          .drop(columns=["route", "correct", "dropped"]) \
          .to_csv("track_record.csv", index=False, encoding="utf-8-sig")
    pd.set_option("display.width", 250)
    pd.set_option("display.max_columns", 30)
    print("\n[노선별 화면 수치]")
    print(routes.to_string(index=False))
    print("\n[전체 집계]")
    print(overall.to_string(index=False))
    print("\nsummary_routes.csv, summary_overall.csv, track_record.csv 저장")


if __name__ == "__main__":
    main()
