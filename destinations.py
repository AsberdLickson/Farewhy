"""여행지 정보: 기후(평년값), 낮 길이, 현지 공휴일, 주요 축제.

- 기후: load_climate.py가 Open-Meteo에서 받아 만든 climate.json (2016~2025년 평균)
- 낮 길이: 위도와 날짜로 계산 (데이터 필요 없음)
- 현지 공휴일: holidays 라이브러리 (실행 중 계산, 키·호출 없음)
- 축제: 아래 FESTIVALS 목록 (매년 반복되는 대표 행사만, 날짜는 해마다 달라질 수 있음)
"""
import json
import math
import os
from datetime import date, timedelta

DEST = {
    "ICN-TYO": {"city": "도쿄", "country": "JP", "lat": 35.68, "lon": 139.69, "tz": 9},
    "ICN-OSA": {"city": "오사카", "country": "JP", "lat": 34.69, "lon": 135.50, "tz": 9},
    "ICN-FUK": {"city": "후쿠오카", "country": "JP", "lat": 33.59, "lon": 130.40, "tz": 9},
    "ICN-TPE": {"city": "타이베이", "country": "TW", "lat": 25.03, "lon": 121.57, "tz": 8},
    "ICN-BKK": {"city": "방콕", "country": "TH", "lat": 13.76, "lon": 100.50, "tz": 7},
    "ICN-DAD": {"city": "다낭", "country": "VN", "lat": 16.05, "lon": 108.22, "tz": 7},
}
SEOUL = {"city": "서울", "lat": 37.57, "lon": 126.98, "tz": 9}

# (해당 월 목록, 이름, 시기, 한 줄 메모)
FESTIVALS = {
    "ICN-TYO": [([1], "하쓰모데 (새해 신사 참배)", "1/1~1/3", "메이지 신궁 등 주요 신사가 매우 붐벼요"),
                ([3, 4], "벚꽃 시즌", "3월 말~4월 초", "공원·강변 꽃놀이 인파"),
                ([5], "산자 마쓰리", "5월 셋째 주말", "아사쿠사 일대 대형 마쓰리"),
                ([7], "스미다강 불꽃놀이", "7월 마지막 토요일", "도쿄 대표 여름 불꽃놀이")],
    "ICN-OSA": [([1], "하쓰모데 (새해 신사 참배)", "1/1~1/3", "주요 신사가 매우 붐벼요"),
                ([3, 4], "벚꽃 시즌", "3월 말~4월 초", "오사카성 공원 등"),
                ([7], "덴진 마쓰리", "7/24~7/25", "일본 3대 마쓰리, 강 위 불꽃놀이"),
                ([9], "기시와다 단지리 마쓰리", "9월 중순", "수레를 끌고 달리는 축제")],
    "ICN-FUK": [([1], "하쓰모데 (새해 신사 참배)", "1/1~1/3", "주요 신사가 붐벼요"),
                ([5], "하카타 돈타쿠", "5/3~5/4", "골든위크 거리 퍼레이드"),
                ([7], "하카타 기온 야마카사", "7/1~7/15", "가마를 메고 달리는 전통 축제")],
    "ICN-TPE": [([12], "타이베이 101 새해 불꽃놀이", "12/31 자정", "주변 교통 통제와 인파"),
                ([1, 2], "춘절 (음력 설)", "음력 1/1 전후", "연휴 동안 문 닫는 상점·식당이 많아요"),
                ([2, 3], "핑시 천등 축제", "정월대보름(음력 1/15) 무렵", "하늘에 풍등을 날리는 행사")],
    "ICN-BKK": [([4], "송끄란 (물 축제)", "4/13~4/15", "태국 새해, 거리 물놀이"),
                ([11], "로이 끄라통", "음력 12월 보름 (보통 11월)", "강에 등불을 띄우는 축제"),
                ([12], "새해 카운트다운", "12/31", "짜오프라야강 일대 불꽃놀이")],
    "ICN-DAD": [([1, 2], "뗏 (음력 설)", "음력 1/1 전후", "연휴 동안 문 닫는 상점·식당이 많아요"),
                ([6, 7], "다낭 국제 불꽃 축제", "보통 6~7월 주말", "한강(Han River) 변 국제 불꽃 경연")],
}

# 공휴일 이름 한글화 (영문 이름에 포함된 단어 기준, 없으면 영문 그대로)
_KO = [("Lunar New Year", "음력 설"), ("New Year's Eve", "새해 전날"), ("Tet", "뗏 (음력 설)"), ("Chinese New Year", "춘절"),
       ("Spring Festival", "춘절"), ("New Year", "새해"), ("Songkran", "송끄란"),
       ("Coming of Age", "성인의 날"), ("Foundation", "건국기념일"), ("Emperor", "천황 탄생일"),
       ("Vernal Equinox", "춘분"), ("Autumnal Equinox", "추분"), ("Showa", "쇼와의 날"),
       ("Constitution", "헌법기념일"), ("Greenery", "녹색의 날"), ("Children", "어린이날"),
       ("Marine", "바다의 날"), ("Mountain", "산의 날"), ("Respect for the Aged", "경로의 날"),
       ("Sports", "스포츠의 날"), ("Culture", "문화의 날"), ("Labor Thanksgiving", "근로감사의 날"),
       ("Tomb Sweeping", "청명절"), ("Dragon Boat", "단오절"), ("Mid-Autumn", "중추절"),
       ("National Day", "국경일"), ("Peace Memorial", "평화기념일"), ("Hung Kings", "훙왕 기념일"),
       ("Reunification", "남부 해방 기념일"), ("Labor Day", "노동절"), ("Labour Day", "노동절"),
       ("Chakri", "짜끄리 왕조 기념일"), ("Makha Bucha", "마카부차"), ("Visakha Bucha", "위사카부차"),
       ("Asarnha Bucha", "아사라하부차"), ("Khao Phansa", "카오판사"), ("Coronation", "국왕 대관식 기념일"),
       ("Christmas", "성탄절"), ("Constitution Day", "헌법 기념일")]


def ko_name(name):
    for key, ko in _KO:
        if key.lower() in name.lower():
            return f"{ko}"
    return name


# 낮 길이 -------------------------------------------------------------------
def day_length(lat, d):
    """일출~일몰 시간(시간 단위). 대기 굴절을 반영한 일반적인 천문 공식."""
    n = d.timetuple().tm_yday
    decl = math.radians(23.44) * math.sin(2 * math.pi * (284 + n) / 365)
    phi = math.radians(lat)
    cos_h = (math.cos(math.radians(90.833)) - math.sin(phi) * math.sin(decl)) / (math.cos(phi) * math.cos(decl))
    cos_h = max(-1.0, min(1.0, cos_h))
    return 2 * math.degrees(math.acos(cos_h)) / 15


def sun_times(lat, lon, tz, d):
    """일출·일몰 현지 시각(시간 단위 소수). 태양 남중 시각 = 12시 - 균시차 - 경도 보정."""
    n = d.timetuple().tm_yday
    b = 2 * math.pi * (n - 81) / 364
    eot = 9.87 * math.sin(2 * b) - 7.53 * math.cos(b) - 1.5 * math.sin(b)   # 균시차(분)
    noon = 12 - eot / 60 - (lon - tz * 15) * 4 / 60
    half = day_length(lat, d) / 2
    return noon - half, noon + half


def clock(hours):
    h = int(hours)
    m = int(round((hours - h) * 60))
    if m == 60:
        h, m = h + 1, 0
    return f"{h:02d}:{m:02d}"


def hm(hours):
    h = int(hours)
    m = int(round((hours - h) * 60))
    if m == 60:
        h, m = h + 1, 0
    return f"{h}시간 {m}분"


def daylight_summary(route, d):
    info = DEST[route]
    city = day_length(info["lat"], d)
    seoul = day_length(SEOUL["lat"], d)
    rise, set_ = sun_times(info["lat"], info["lon"], info["tz"], d)
    diff = (city - seoul) * 60
    mins = int(round(abs(diff)))
    gap = (f"{mins // 60}시간" + (f" {mins % 60}분" if mins % 60 else "")) if mins >= 60 else f"{mins}분"
    comp = "서울과 비슷해요" if abs(diff) < 10 else f"서울보다 {gap} {'길어요' if diff > 0 else '짧아요'}"
    return {"hours": city, "text": hm(city), "seoul_text": hm(seoul), "compare": comp,
            "sunrise": clock(rise), "sunset": clock(set_)}


# 기후 ----------------------------------------------------------------------
_CLIMATE = None


def climate():
    global _CLIMATE
    if _CLIMATE is None:
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "climate.json")
        try:
            with open(path, encoding="utf-8") as f:
                _CLIMATE = json.load(f)
        except FileNotFoundError:
            _CLIMATE = {}
    return _CLIMATE


def month_climate(route, month):
    c = climate().get(route, {}).get("months", {}).get(str(month))
    return c


def climate_text(route, month):
    c = month_climate(route, month)
    if not c:
        return None
    feel = ("더워요" if c["tmax"] >= 30 else "따뜻해요" if c["tmax"] >= 24 else
            "선선해요" if c["tmax"] >= 16 else "쌀쌀해요" if c["tmax"] >= 8 else "추워요")
    return (f"{month}월 평년: 최고 {c['tmax']:.0f}℃ / 최저 {c['tmin']:.0f}℃ ({feel}) · "
            f"비 오는 날 약 {c['rain_days']:.0f}일 (강수 {c['precip']:.0f}mm)")


# 현지 공휴일 -----------------------------------------------------------------
def local_holidays(route, start, end):
    """[(날짜, 한글 이름, 원래 이름)] · holidays 라이브러리가 없으면 빈 목록."""
    try:
        import holidays as hl
    except ImportError:
        return []
    code = DEST[route]["country"]
    years = list(range(start.year, end.year + 1))
    try:
        h = hl.country_holidays(code, years=years, language="en_US")
    except Exception:
        try:
            h = hl.country_holidays(code, years=years)
        except Exception:
            return []
    out = [(d, ko_name(n), n) for d, n in h.items() if start <= d <= end]
    return sorted(out)


def festivals(route, months):
    months = set(months)
    return [f for f in FESTIVALS.get(route, []) if months & set(f[0])]


def months_between(start, end):
    ms, d = [], date(start.year, start.month, 1)
    while d <= end:
        ms.append(d.month)
        d = date(d.year + (d.month == 12), d.month % 12 + 1, 1)
    return ms


def briefing(route, today, trip_start, trip_end, horizon_days=60):
    """관심 여행지 카드에 쓸 요약."""
    soon_end = today + timedelta(days=horizon_days)
    window_start = trip_start - timedelta(days=3)
    window_end = trip_end + timedelta(days=3)
    return {
        "city": DEST[route]["city"],
        "climate": climate_text(route, trip_start.month),
        "daylight": daylight_summary(route, trip_start),
        "trip_holidays": local_holidays(route, window_start, window_end),
        "soon_holidays": local_holidays(route, today, soon_end),
        "trip_festivals": festivals(route, months_between(trip_start, trip_end)),
        "soon_festivals": festivals(route, months_between(today, soon_end)),
    }
