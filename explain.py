"""④단계: '왜 이런 판단인가'를 AI(Gemini)로 설명하고 reports 테이블에 저장합니다.

흐름 (노선마다)
  1. analyze.judge_route()로 판단을 만든다
  2. insights.build()가 판단을 7개 관점의 사실로 풀고, 관점마다 신뢰 수준을 계산한다
     (판단 이유 · 가격 위치 · 최근 흐름 · 노선 특성 · 다른 노선 비교 · 대안 · 여행 정보)
  3. Gemini에게 '사실에 있는 것만, 관점을 밝혀서' 설명하게 한다 (JSON)
  4. 검증: 숫자가 사실에 있는지, 판단과 다른 말을 하지 않는지, 관점 이름이 올바른지
     - 신뢰 수준은 AI가 아니라 코드가 계산한 값으로 덮어쓴다
     - 통과 → AI 설명 / 실패 → 사실로 만든 기본 설명 (AI 원문은 raw에 보관)
  5. reports 테이블에 노선·날짜별 한 건으로 덮어쓴다

사용법
    py explain.py               # 6개 노선 설명 생성 후 저장
    py explain.py --dry-run     # 저장하지 않고 화면에만 출력 (AI는 호출함)
    py explain.py --no-llm      # AI 없이 기본 설명으로만
    py explain.py --force       # 근거가 같아도 다시 생성
"""
import argparse
import hashlib
import json
import os
import re
import sys
import time
from datetime import date, datetime

import requests

import insights
from analyze import CITY, KST, backtest, judge_all, judge_route, load_data
from collect import ROUTES, SERP_OUTBOUND, SERP_RETURN
from db import load_env, upsert

GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta"
# 설명 품질을 위해 Flash를 먼저, 안 되면 Flash-Lite, 그래도 안 되면 모델 목록에서 찾습니다.
MODEL_CANDIDATES = ["gemini-flash-latest", "gemini-flash-lite-latest"]

SYSTEM_PROMPT = """너는 항공권 가격 판단의 '이유'를 설명하는 도우미다. 사람이 스스로 결정할 수 있게 돕는 것이 목적이다.

[사실]은 관점별로 나뉘어 있고, 관점마다 (신뢰 높음/보통/낮음)이 붙어 있다. 반드시 지켜라.
1. [사실]에 적힌 내용과 숫자만 쓴다. 새 숫자·날짜·항공사·행사·뉴스·수요 통계를 만들지 않는다.
2. 숫자는 [사실]에 적힌 형태 그대로 옮긴다. 반올림하거나 바꾸지 않는다.
3. 두 가지 '왜'를 구분한다.
   - 왜 이런 판단인가: [판단 이유] 관점을 근거로 '~때문에 ~로 판단했어요'처럼 분명하게 쓴다.
   - 왜 가격이 이런가: [변화 요인] 관점을 근거로 쓴다. 요인 앞의 [근거 수준]을 말투에 그대로 반영한다.
     데이터로 확인 → '~로 확인돼요' / 같은 시기 관찰 → '같은 시기에 ~이 있었지만 원인인지는 확인되지 않았어요' /
     일반적 경향 → '보통 ~하는 경향이 있어요' / 확인 불가 → '~는 확인할 수 없어요'.
     '때문에'는 [판단 이유]에만 쓰고, 가격 변화에는 쓰지 않는다.
     '데이터로 확인'은 관찰(함께 움직였다·다르게 움직였다·하루 급락했다)이 확인됐다는 뜻이지 원인이 확인됐다는 뜻이 아니다.
     '요인이 작용한 것으로 확인'처럼 원인을 확인한 듯 쓰지 않는다.
4. 판단(살 만함/지켜보기/기다리기)을 바꾸거나 반대로 권하지 않는다.
5. 환율·유류할증료는 [변화 요인]에 적힌 정도(간접 영향 가능, 같은 시기 관찰)를 넘어 원인으로 단정하지 않는다.
6. points는 6~9개. 각 항목에 그 문장의 근거가 된 관점 이름을 section에 정확히 적는다.
   [판단 이유]를 맨 앞에, 그다음 가격 위치 → 최근 흐름 → 변화 요인 → 노선 특성 → 다른 노선 비교 → 대안 → 여행 정보 순서로.
   [변화 요인]에서는 근거 수준이 가장 높은 요인 1~2개를 골라 '가격이 왜 이렇게 움직였는지'를 설명한다.
   한 문장에 사실 하나만 늘어놓지 말고, 사실이 판단에 어떤 의미인지 이어서 설명한다.
   예: '하루 평균 등락 폭이 4.2%라 며칠 사이에도 가격이 크게 바뀔 수 있어요'
7. 신뢰가 '낮음'인 관점의 내용은 문장 안에서도 '데이터가 부족해 참고만 하세요'처럼 낮다는 걸 밝힌다.
   신뢰가 '높음'·'보통'인 관점은 사실과 그 의미만 쓴다. '보통'이면 '~일 수 있어요'처럼 단정하지 않는 말투면 충분하다.
   신뢰 수준·데이터 양·참고 여부에 대한 말은 화면이 배지로 따로 보여주므로 본문에 쓰지 않는다.
8. caution에는 이 설명 전체에서 가장 조심해야 할 한계 하나를 쓴다. (예: 뉴스·사건 데이터가 없어 그런 원인은 확인할 수 없다는 점)
9. 모든 문장은 한국어 해요체(~예요, ~어요)로 쓴다.
아래 JSON 형식으로만 답한다:
{"headline": "판단과 핵심 이유를 담은 한 문장 (45자 이내)",
 "points": [{"section": "판단 이유", "text": "..."}, ...],
 "caution": "가장 조심해야 할 한계 한 문장"}"""


# 숫자·판단 검증 ---------------------------------------------------------------
NUM_RE = re.compile(r"\d[\d,]*(?:\.\d+)?")


def numbers_in(text):
    """'401,471원', '-3.9%', '12/26' → {'401471', '3.9', '12', '26'}"""
    out = set()
    for m in NUM_RE.findall(text):
        n = m.replace(",", "").rstrip(".")
        if n:
            out.add(n.lstrip("0") or "0")
    return out


def answer_text(answer):
    pts = answer.get("points", [])
    texts = [p.get("text", "") if isinstance(p, dict) else str(p) for p in pts]
    return " ".join([answer.get("headline", ""), *texts, answer.get("caution", "")])


def validate(answer, facts_text):
    """AI 답변의 숫자 중 사실 목록에 없는 것. 한 자리 숫자(1~9)는 문장 표현이라 제외."""
    allowed = numbers_in(facts_text)
    said = numbers_in(answer_text(answer))
    return sorted(n for n in said - allowed if not (n.isdigit() and int(n) < 10))


def verdict_conflict(answer, verdict):
    text = answer_text(answer)
    words = {"살 만함": ["기다리세요", "기다려 보", "지켜보세요", "지켜볼 때", "지켜보는 게"],
             "기다리기": ["지금 사세요", "살 만해요", "살 만한", "지켜볼 때"],
             "지켜보기": ["지금 사세요", "기다리세요", "살 만해요"]}.get(verdict, [])
    return [w for w in words if w in text]


def check_shape(answer, sections):
    if not (isinstance(answer, dict) and isinstance(answer.get("headline"), str)
            and isinstance(answer.get("points"), list) and 3 <= len(answer["points"]) <= 10):
        return False
    return all(isinstance(p, dict) and p.get("section") in sections and isinstance(p.get("text"), str)
               for p in answer["points"])


# 기본 설명 (AI가 없거나 검증 실패 시) -------------------------------------------
def template_answer(res, sec):
    head = {"살 만함": "최근 가격 흐름에서 싼 편이라 살 만해요",
            "기다리기": "최근 가격 흐름에서 비싼 편이라 기다려 볼 만해요",
            "지켜보기": "싸지도 비싸지도 않은 중간 가격대라 지켜볼 때예요"}.get(res["verdict"], "판단할 데이터가 부족해요")
    pts = []
    for k, items in sec.items():
        pts += [{"section": k, "text": x} for x in items[:2]]
    return {"headline": f"{res['city']}: {head}", "points": pts[:10],
            "caution": "가격은 매일 바뀌고, 이 설명은 과거 흐름에 기반한 참고 정보예요."}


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


class _Fail:
    """응답 시간 초과·연결 끊김을 '서버 혼잡(503)'처럼 다루기 위한 가짜 응답."""
    status_code = 503


def _post(model, key, body):
    try:
        return requests.post(f"{GEMINI_URL}/models/{model}:generateContent",
                             headers={"x-goog-api-key": key}, json=body, timeout=60)
    except (requests.Timeout, requests.ConnectionError):
        return _Fail()


def call_gemini(facts_text, key):
    """(답변 dict, 모델 이름)을 돌려줍니다. 실패하면 예외."""
    body = {
        "systemInstruction": {"parts": [{"text": SYSTEM_PROMPT}]},
        "contents": [{"role": "user", "parts": [{"text": f"[사실]\n{facts_text}"}]}],
        "generationConfig": {"temperature": 0.2, "responseMimeType": "application/json"},
    }
    candidates = ([os.environ["GEMINI_MODEL"]] if os.environ.get("GEMINI_MODEL") else []) \
        + MODEL_CANDIDATES + ([_model_cache["ok"]] if "ok" in _model_cache else [])
    if os.environ.get("NO_LITE"):            # --no-lite: Flash만 사용
        candidates = [m for m in candidates if "lite" not in m]
    tried = []
    for attempt in range(2):
        for model in dict.fromkeys(candidates):
            r = _post(model, key, body)
            tried.append(f"{model}:{r.status_code}")
            if r.status_code == 404:
                continue
            if r.status_code in (429, 500, 502, 503, 504):
                # 429 = 분당 한도, 5xx = 구글 서버 혼잡 → 잠시 쉬었다 한 번 더
                time.sleep(20 if r.status_code == 429 else 8)
                r = _post(model, key, body)
                if r.status_code in (429, 500, 502, 503, 504):   # 그래도 안 되면 다음 모델(Flash-Lite)로
                    tried.append(f"{model}:{r.status_code}")
                    continue
            r.raise_for_status()
            text = r.json()["candidates"][0]["content"]["parts"][0]["text"]
            _model_cache["ok"] = model
            _model_cache["tried"] = tried
            return json.loads(text), model
        if attempt == 0 and all(t.endswith(":404") for t in tried):   # 별칭이 모두 없을 때만 실제 목록에서 찾기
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


HEDGE = ("데이터가 부족", "단정할 수 없", "참고만 하", "신뢰는", "신뢰가 ")


CAUSAL_FIX = [(r"요인이 작용한 것으로 확인돼요", "요인이 있었을 수 있지만 어떤 요인인지는 확인되지 않았어요"),
              (r"요인이 작용했어요", "요인이 있었을 수 있어요")]


def clean_text(text, conf_level):
    """배지와 겹치는 신뢰 표현을 걷어냄. 신뢰 '낮음' 관점은 그대로 둠."""
    text = re.sub(r"\s*\([^)]*신뢰[^)]*\)", "", text).strip()
    for pat, rep in CAUSAL_FIX:
        text = re.sub(pat, rep, text)
    if conf_level == "낮음":
        return text
    parts = re.split(r"(?<=[.!?요])\s+", text)
    keep = [x for x in parts if not any(h in x for h in HEDGE)]
    return " ".join(keep).strip()


def explain_route(d, route, key, results, bt, use_llm=True):
    res = next((r for r in results if r["route"] == route), None) or judge_route(d, route)
    today = datetime.now(KST).date()
    sec, conf, overall, why = insights.build(d, res, results, bt, today,
                                             date.fromisoformat(SERP_OUTBOUND), date.fromisoformat(SERP_RETURN))
    facts_text = insights.facts_text(res, sec, conf, overall, why)
    row = {
        "route": route, "day": today.isoformat(),
        "verdict": res["verdict"], "confidence": overall,
        "facts": {"text": facts_text, "sections": sec, "section_confidence": conf},
        "facts_hash": hashlib.sha1(facts_text.encode()).hexdigest()[:12],
        "raw": None, "bad_numbers": [], "model": None,
    }
    answer, source, validated = None, "template", True
    if use_llm and key:
        try:
            ai, model = call_gemini(facts_text, key)
            row["raw"], row["model"] = json.dumps(ai, ensure_ascii=False), model
            if not check_shape(ai, list(sec)):
                row["bad_numbers"] = ["형식 오류"]
                validated = False
            else:
                bad = validate(ai, facts_text) + [f"판단 불일치: {w}" for w in verdict_conflict(ai, res["verdict"])]
                row["bad_numbers"] = bad
                if bad:
                    validated = False
                else:
                    answer, source = ai, "gemini"
        except Exception as e:                # AI가 실패해도 기본 설명으로 저장은 합니다
            row["raw"] = f"오류: {e}"
            validated = False
    if answer is None:
        answer = template_answer(res, sec)
    # 신뢰 수준은 AI 답과 상관없이 코드가 계산한 값으로 붙입니다
    items = []
    for p in answer["points"]:
        c = conf.get(p["section"], "보통")
        text = clean_text(p["text"], c)
        if text:
            items.append({"section": p["section"], "text": text, "confidence": c})
    row.update(headline=answer["headline"],
               points={"items": items, "overall": overall, "why": why},
               caution=answer.get("caution", ""), source=source, validated=validated)
    return row


def main():
    load_env()
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--no-llm", action="store_true")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--no-lite", action="store_true", help="Flash만 쓰고, 실패한 노선은 저장하지 않음")
    ap.add_argument("--only", default="", help="일부 노선만 (예: --only 오사카,방콕)")
    args = ap.parse_args()

    if args.no_lite:
        os.environ["NO_LITE"] = "1"
    key = os.environ.get("GEMINI_KEY")
    if not key and not args.no_llm:
        print("[안내] GEMINI_KEY가 없어 기본 설명으로 저장합니다.")

    d = load_data()
    results = judge_all(d)
    bt, _ = backtest(d)
    done = {} if (args.force or args.dry_run) else today_hashes()
    rows = []
    for r in ROUTES:
        route = r["route"]
        if args.only and CITY[route] not in args.only and route not in args.only:
            continue
        row = explain_route(d, route, None, results, bt, use_llm=False)   # 지문 계산용 (AI 호출 없음)
        if done.get(route, (None, None)) == (row["facts_hash"], "gemini"):
            print(f"[{CITY[route]}] 근거가 오늘 만든 것과 같아 건너뜀")
            continue
        if not args.no_llm and key:
            row = explain_route(d, route, key, results, bt)
        if args.no_lite and row["source"] != "gemini":
            print(f"\n[{CITY[route]}] Flash 실패 → 저장하지 않고 기존 설명 유지 ({str(row['raw'])[:120]})")
            continue
        rows.append(row)
        fails = [t for t in _model_cache.get("tried", []) if not t.endswith(":200")]
        mark = "AI·검증 통과" if row["source"] == "gemini" else (
            ("기본 설명 (AI 호출 실패: " + row["raw"][4:60] + ")") if str(row["raw"]).startswith("오류:")
            else f"기본 설명 (AI 검증 실패: {row['bad_numbers']})" if row["raw"] else "기본 설명")
        print(f"\n[{CITY[route]}] {row['verdict']} · {mark}" + (f" · {row['model']}" if row["model"] else ""))
        if row["source"] == "gemini" and fails:
            print(f"  (앞선 시도: {', '.join(fails)})")
        print("  " + row["headline"])
        for p in row["points"]["items"]:
            print(f"   - [{p['section']} · 신뢰 {p['confidence']}] {p['text']}")
        print(f"  ※ {row['caution']}")
        print(f"  설명 종합 신뢰도: {row['points']['overall']} — " + " / ".join(row["points"]["why"]))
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
