"""④단계: '왜 이런 판단인가'를 AI(Gemini)로 설명하고 reports 테이블에 저장합니다.

흐름 (노선마다)
  1. analyze.judge_route()로 판단과 근거 문장을 만든다
  2. 근거를 '사실 목록' 텍스트로 정리한다 (AI가 볼 수 있는 유일한 정보)
  3. Gemini에게 '사실에 있는 것만 써라'는 규칙과 함께 보낸다 (JSON으로 답하게 함)
  4. 숫자 검증: AI 답변 속 숫자가 모두 사실 목록에 있는지 확인한다
     - 통과 → AI 설명 저장 / 실패 → 템플릿 설명 저장 (AI 원문은 raw에 보관)
  5. reports 테이블에 노선·날짜별 한 건으로 덮어쓴다
     - 근거가 오늘 이미 만든 것과 같으면 AI를 다시 부르지 않는다

사용법
    py explain.py               # 6개 노선 설명 생성 후 저장
    py explain.py --dry-run     # 저장하지 않고 화면에만 출력 (AI는 호출함)
    py explain.py --no-llm      # AI 없이 템플릿으로만 (키 없이 흐름 점검용)
    py explain.py --force       # 근거가 같아도 다시 생성
"""
import argparse
import hashlib
import json
import os
import re
import sys
import time
from datetime import datetime

import requests

from analyze import CITY, KST, judge_route, load_data
from collect import ROUTES
from db import load_env, upsert

GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta"
# 모델 이름은 자주 바뀌므로 '항상 최신' 별칭을 먼저 쓰고, 안 되면 목록에서 찾습니다.
MODEL_CANDIDATES = ["gemini-flash-lite-latest", "gemini-flash-latest"]

SYSTEM_PROMPT = """너는 항공권 가격 판단을 설명하는 도우미다. 반드시 아래 규칙을 지켜라.
1. [사실]에 적힌 내용과 숫자만 쓴다. 새로운 숫자, 날짜, 항공사, 행사, 뉴스, 수요 통계를 만들지 않는다.
2. 숫자는 [사실]에 적힌 형태 그대로 옮긴다. 반올림하거나 '약 40만 원'처럼 바꾸지 않는다.
3. 원인을 단정하지 않는다. 가격 변화와 다른 사실이 같은 시기에 나타났으면
   '~와 함께 나타났어요', '~의 영향일 수 있어요'처럼 쓴다.
4. 근거가 부족하면 '뚜렷한 원인을 찾기 어려워요'라고 쓴다.
5. [사실]의 판단(살 만함/지켜보기/기다리기)을 바꾸거나 반대로 권하지 않는다.
6. 환율은 현지 경비 참고 정보다. 항공권 가격 변화의 원인으로 연결하지 않는다.
7. '~와 함께 나타났어요'는 서로 다른 두 사실이 같은 시기에 실제로 함께 변했을 때만 쓴다.
   막연히 '여러 요인이 함께 나타났다'고 쓰지 않는다.
8. points 순서: ① 판단의 핵심 이유(가격 위치·구글 수준) ② 최근 7일 가격 변화 ③ 그 밖의 참고 사실.
   공휴일처럼 모든 노선에 공통인 사실은 한 문장으로 짧게 쓴다.
9. 한국어 해요체로, 짧고 쉽게 쓴다.
아래 JSON 형식으로만 답한다:
{"headline": "판단을 요약한 한 문장 (40자 이내)",
 "points": ["근거를 풀어 쓴 문장 2~4개"],
 "caution": "이 판단을 볼 때 주의할 점 한 문장"}"""


# 1~2. 근거를 사실 목록으로 ---------------------------------------------------
def build_facts(res):
    """judge_route 결과를 AI에게 줄 사실 목록(텍스트)과 저장용 dict로 만듭니다."""
    lines = [
        f"노선: 인천 → {res['city']}",
        f"대상 일정: 왕복 {res['outbound']} ~ {res['return']}",
        f"판단: {res['verdict']} (신뢰도 {res['confidence']})",
    ]
    if res.get("current"):
        lines.append(f"현재 왕복 최저가: {res['current']:,}원")
    lines += [f"근거: {x}" for x in res["reasons"]]
    if res.get("oneway_now"):
        lines.append(f"참고 - 편도 최저가(12~2월 출발): {res['oneway_now']:,}원, "
                     f"직전 수집 대비 {res['oneway_change']:+.1f}%")
    text = "\n".join(lines)
    data = {k: (str(v) if not isinstance(v, (int, float, str, list, type(None))) else v)
            for k, v in res.items()}
    return text, data


# 4. 숫자 검증 ---------------------------------------------------------------
NUM_RE = re.compile(r"\d[\d,]*(?:\.\d+)?")


def numbers_in(text):
    """'401,471원', '-3.9%', '12/26' → {'401471', '3.9', '12', '26'}"""
    out = set()
    for m in NUM_RE.findall(text):
        n = m.replace(",", "").rstrip(".")
        if n:
            out.add(n.lstrip("0") or "0")
    return out


def validate(answer, facts_text):
    """AI 답변의 숫자 중 사실 목록에 없는 것을 찾습니다. 한 자리 숫자(1~9)는 문장 표현이라 제외."""
    allowed = numbers_in(facts_text)
    said = numbers_in(" ".join([answer.get("headline", ""), *answer.get("points", []),
                                answer.get("caution", "")]))
    bad = sorted(n for n in said - allowed if not (n.isdigit() and int(n) < 10))
    return bad


def verdict_conflict(answer, verdict):
    """AI가 판단과 다른 판단 단어를 쓰면 실패로 봅니다 (예: '살 만함'인데 '기다리세요')."""
    text = " ".join([answer.get("headline", ""), *answer.get("points", []), answer.get("caution", "")])
    words = {"살 만함": ["기다리기", "기다리세요", "지켜보기"],
             "기다리기": ["살 만함", "지금 사세요", "지켜보기"],
             "지켜보기": ["살 만함", "기다리기", "지금 사세요", "기다리세요"]}.get(verdict, [])
    return [w for w in words if w in text]


def check_shape(answer):
    return (isinstance(answer, dict) and isinstance(answer.get("headline"), str)
            and isinstance(answer.get("points"), list) and 1 <= len(answer["points"]) <= 5
            and all(isinstance(p, str) for p in answer["points"])
            and isinstance(answer.get("caution", ""), str))


# 템플릿 (AI가 없거나 검증 실패 시) -------------------------------------------
def template_answer(res):
    head = {"살 만함": "최근 가격 흐름에서 싼 편이에요",
            "기다리기": "최근 가격 흐름에서 비싼 편이에요",
            "지켜보기": "싸지도 비싸지도 않은 중간 가격대예요"}.get(res["verdict"], "판단할 데이터가 부족해요")
    return {
        "headline": f"{res['city']}: {res['verdict']} — {head}",
        "points": res["reasons"][:4],
        "caution": "가격은 매일 바뀌고, 이 판단은 과거 흐름에 기반한 참고 정보예요.",
    }


# 3. Gemini 호출 -------------------------------------------------------------
_model_cache = {}


def _list_flash_models(key):
    r = requests.get(f"{GEMINI_URL}/models", headers={"x-goog-api-key": key}, timeout=20)
    r.raise_for_status()
    names = [m["name"].split("/")[-1] for m in r.json().get("models", [])
             if "generateContent" in m.get("supportedGenerationMethods", [])]
    lite = [n for n in names if "flash" in n and "lite" in n]
    flash = [n for n in names if "flash" in n and "lite" not in n]
    return lite + flash


def call_gemini(facts_text, key):
    """(답변 dict, 모델 이름)을 돌려줍니다. 실패하면 예외."""
    body = {
        "systemInstruction": {"parts": [{"text": SYSTEM_PROMPT}]},
        "contents": [{"role": "user", "parts": [{"text": f"[사실]\n{facts_text}"}]}],
        "generationConfig": {"temperature": 0.2, "responseMimeType": "application/json"},
    }
    candidates = ([os.environ["GEMINI_MODEL"]] if os.environ.get("GEMINI_MODEL") else []) \
        + ([_model_cache["ok"]] if "ok" in _model_cache else []) + MODEL_CANDIDATES
    tried = []
    for attempt in range(2):
        for model in dict.fromkeys(candidates):
            r = requests.post(f"{GEMINI_URL}/models/{model}:generateContent",
                              headers={"x-goog-api-key": key}, json=body, timeout=60)
            tried.append(f"{model}:{r.status_code}")
            if r.status_code == 404:
                continue
            if r.status_code == 429:          # 분당 한도 → 잠시 쉬었다 다시
                time.sleep(20)
                r = requests.post(f"{GEMINI_URL}/models/{model}:generateContent",
                                  headers={"x-goog-api-key": key}, json=body, timeout=60)
            r.raise_for_status()
            text = r.json()["candidates"][0]["content"]["parts"][0]["text"]
            _model_cache["ok"] = model
            return json.loads(text), model
        if attempt == 0:                      # 별칭이 모두 없으면 실제 목록에서 찾기
            candidates = _list_flash_models(key)[:3]
    raise RuntimeError(f"사용할 수 있는 Gemini 모델을 찾지 못했습니다 ({', '.join(tried)})")


# 5. 저장 --------------------------------------------------------------------
def today_hashes():
    """오늘 이미 저장된 노선별 근거 지문 (같으면 AI를 다시 부르지 않음)."""
    url = f"{os.environ['SUPABASE_URL'].rstrip('/')}/rest/v1/reports"
    key = os.environ["SUPABASE_KEY"]
    headers = {"apikey": key}
    if key.startswith("eyJ"):
        headers["Authorization"] = f"Bearer {key}"
    today = datetime.now(KST).date().isoformat()
    r = requests.get(url, params={"select": "route,facts_hash,source", "day": f"eq.{today}"},
                     headers=headers, timeout=20)
    r.raise_for_status()
    return {x["route"]: (x["facts_hash"], x["source"]) for x in r.json()}


def explain_route(d, route, key, use_llm=True):
    res = judge_route(d, route)
    facts_text, facts = build_facts(res)
    row = {
        "route": route, "day": datetime.now(KST).date().isoformat(),
        "verdict": res["verdict"], "confidence": res["confidence"],
        "facts": {"text": facts_text, **facts},
        "facts_hash": hashlib.sha1(facts_text.encode()).hexdigest()[:12],
        "raw": None, "bad_numbers": [], "model": None,
    }
    answer, source, validated = None, "template", True
    if use_llm and key:
        try:
            ai, model = call_gemini(facts_text, key)
            row["raw"], row["model"] = json.dumps(ai, ensure_ascii=False), model
            if not check_shape(ai):
                row["bad_numbers"] = ["형식 오류"]
                validated = False
            else:
                bad = validate(ai, facts_text) + [f"판단 불일치: {w}" for w in verdict_conflict(ai, res["verdict"])]
                row["bad_numbers"] = bad
                if bad:
                    validated = False
                else:
                    answer, source = ai, "gemini"
        except Exception as e:                # AI가 실패해도 템플릿으로 저장은 합니다
            row["raw"] = f"오류: {e}"
            validated = False
    if answer is None:
        answer = template_answer(res)
    row.update(headline=answer["headline"], points=answer["points"],
               caution=answer.get("caution", ""), source=source, validated=validated)
    return row


def main():
    load_env()
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--no-llm", action="store_true")
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()

    key = os.environ.get("GEMINI_KEY")
    if not key and not args.no_llm:
        print("[안내] GEMINI_KEY가 없어 템플릿 설명으로 저장합니다.")

    d = load_data()
    done = {} if (args.force or args.dry_run) else today_hashes()
    rows = []
    for r in ROUTES:
        route = r["route"]
        res_hash = hashlib.sha1(build_facts(judge_route(d, route))[0].encode()).hexdigest()[:12]
        if done.get(route, (None, None)) == (res_hash, "gemini"):
            print(f"[{CITY[route]}] 근거가 오늘 만든 것과 같아 건너뜀")
            continue
        row = explain_route(d, route, key, use_llm=not args.no_llm)
        rows.append(row)
        mark = "AI·검증 통과" if row["source"] == "gemini" else (
            f"템플릿 (AI 검증 실패: {row['bad_numbers']})" if row["raw"] else "템플릿")
        print(f"\n[{CITY[route]}] {row['verdict']} · {mark}" + (f" · {row['model']}" if row["model"] else ""))
        print("  " + row["headline"])
        for p in row["points"]:
            print("   -", p)
        print("  ※", row["caution"])
        if row["raw"] and row["source"] != "gemini":
            print("  [AI 원문]", row["raw"][:300])
        time.sleep(1)

    if args.dry_run:
        print("\n(--dry-run: 저장하지 않았습니다)")
        return
    if rows:
        print(f"\nreports {upsert('reports', rows, ['route', 'day'])}행 저장")
    passed = sum(r["source"] == "gemini" for r in rows)
    print(f"AI 설명 {passed}/{len(rows)}건 검증 통과")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print("설명 생성 실패:", e)
        sys.exit(1)
