#!/usr/bin/env python3
# probe_plug.py - NH 나무 플러그(PLUG) 1회성 연결·명세 확인 (시세 조회 전용, 주문 API 호출 금지)
# 실행: GitHub Actions 수동 (Secrets: NHPLUG_APP_KEY, NHPLUG_APP_SECRET)
# ① 공개 API 명세(openapi.json) 저장 → docs_plug/ (파라미터 확인용)
# ② 토큰 발급 가능 여부 (해외 서버 접속 확인) — 토큰 값은 출력·저장하지 않음
# ③ 시세 조회 2건 테스트 (삼성전자 현재가·투자자별)
import json, os, datetime as dt
import requests

KST = dt.timezone(dt.timedelta(hours=9))
SPEC_BASE = "https://www.nhplug.com/openapi-docs"
ASSETS = ["krfuture", "gbfuture", "krstock"]
OUT = "data"
SAFE_PREFIXES = ("/krstock/quote/", "/krfuture/quote/", "/gbfuture/quote/")   # 시세 조회만 허용


def safe_call(path, body):
    if not path.startswith(SAFE_PREFIXES):
        raise RuntimeError(f"시세 조회 외 경로 차단: {path}")
    from nhplug import call
    r = call(path, body, raise_on_error=False)
    txt = json.dumps(r, ensure_ascii=False)
    return {"rsp_cd": r.get("rsp_cd") if isinstance(r, dict) else None,
            "rsp_msg": r.get("rsp_msg") if isinstance(r, dict) else None,
            "keys": list(r.keys())[:10] if isinstance(r, dict) else str(type(r)),
            "sample": txt[:1500]}


def main():
    res = {"run_kst": dt.datetime.now(KST).isoformat(timespec="minutes"), "specs": {}, "token": None, "calls": {}}
    os.makedirs("docs_plug", exist_ok=True); os.makedirs(OUT, exist_ok=True)
    for a in ASSETS:
        try:
            r = requests.get(f"{SPEC_BASE}/{a}/openapi.json", timeout=30)
            r.raise_for_status()
            open(f"docs_plug/{a}.openapi.json", "w", encoding="utf-8").write(r.text)
            res["specs"][a] = f"ok {len(r.text)} bytes, paths {len(r.json().get('paths', {}))}"
        except Exception as e:
            res["specs"][a] = f"실패: {type(e).__name__}: {e}"[:300]
    if not (os.environ.get("NHPLUG_APP_KEY") and os.environ.get("NHPLUG_APP_SECRET")):
        res["token"] = "Secrets 미설정"
    else:
        try:
            from nhplug.auth import get_token
            tok = get_token()
            res["token"] = f"발급 성공 (길이 {len(tok)})"
            res["calls"]["currentPrice"] = safe_call("/krstock/quote/v1/currentPrice", {"iem_cd": "005930", "market_cd": "KRX"})
            res["calls"]["currentInvestor"] = safe_call("/krstock/quote/v1/currentInvestor", {"iem_cd": "005930", "market_cd": "KRX", "array_cnt": "5"})
        except Exception as e:
            res["token"] = res["token"] or f"실패: {type(e).__name__}: {e}"[:500]
            res["calls"]["error"] = f"{type(e).__name__}: {e}"[:500]
    with open(f"{OUT}/plug_probe.json", "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=1)
    print(json.dumps({k: v for k, v in res.items() if k != "calls"}, ensure_ascii=False, indent=1))
    print({k: (v.get("rsp_cd"), v.get("rsp_msg")) if isinstance(v, dict) else v for k, v in res["calls"].items()})


if __name__ == "__main__":
    main()
