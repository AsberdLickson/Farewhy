"""기후 평년값 만들기 (한 번만 실행): Open-Meteo 과거 날씨 → climate.json

사용법: py load_climate.py
  - 6개 여행지 + 서울의 2016~2025년 일별 날씨를 받아 월별 평균을 냅니다.
  - 결과 climate.json을 GitHub에 올리면 화면에서 씁니다.
  - Open-Meteo: 키·가입 불필요, 비상업 무료. 데이터 라이선스 CC BY 4.0 (출처 표기 필요)
"""
import json
import time
from collections import defaultdict

import requests

from destinations import DEST, SEOUL

URL = "https://archive-api.open-meteo.com/v1/archive"
START, END = "2016-01-01", "2025-12-31"


def monthly_normals(lat, lon):
    r = requests.get(URL, params={
        "latitude": lat, "longitude": lon, "start_date": START, "end_date": END,
        "daily": "temperature_2m_max,temperature_2m_min,precipitation_sum",
        "timezone": "auto",
    }, timeout=120)
    r.raise_for_status()
    d = r.json()["daily"]
    acc = defaultdict(lambda: {"tmax": [], "tmin": [], "precip": defaultdict(float),
                               "rain": defaultdict(int)})
    for day, tx, tn, p in zip(d["time"], d["temperature_2m_max"],
                              d["temperature_2m_min"], d["precipitation_sum"]):
        y, m = int(day[:4]), int(day[5:7])
        a = acc[m]
        if tx is not None:
            a["tmax"].append(tx)
        if tn is not None:
            a["tmin"].append(tn)
        if p is not None:
            a["precip"][y] += p
            a["rain"][y] += p >= 1.0           # 1mm 이상 온 날을 '비 오는 날'로
    out = {}
    for m, a in sorted(acc.items()):
        years = len(a["precip"]) or 1
        out[str(m)] = {
            "tmax": round(sum(a["tmax"]) / len(a["tmax"]), 1),
            "tmin": round(sum(a["tmin"]) / len(a["tmin"]), 1),
            "precip": round(sum(a["precip"].values()) / years, 1),
            "rain_days": round(sum(a["rain"].values()) / years, 1),
        }
    return out


if __name__ == "__main__":
    result = {"_source": f"Open-Meteo 과거 날씨 (CC BY 4.0), {START[:4]}~{END[:4]}년 평균"}
    for key, info in [*DEST.items(), ("SEOUL", SEOUL)]:
        print(f"{info['city']} 받는 중…", end=" ", flush=True)
        result[key] = {"city": info["city"], "months": monthly_normals(info["lat"], info["lon"])}
        dec = result[key]["months"]["12"]
        print(f"12월 최고 {dec['tmax']}℃ / 최저 {dec['tmin']}℃ / 비 {dec['rain_days']}일")
        time.sleep(1)
    with open("climate.json", "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=1)
    print("climate.json 저장 완료 → GitHub에 올려 주세요")
