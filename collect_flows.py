#!/usr/bin/env python3
# collect_flows.py v1.0 - 투자자별 순매수(금액, 원) 수집: 삼성전자 / SK하이닉스 / KOSPI 전체
# 실행 위치: GitHub Actions (KRX_ID, KRX_PW = GitHub Secrets)
# 출력: data/flows_<code>.csv (최근 60거래일), data/flows_latest.json (요약)
import json, os, sys, datetime as dt

from pykrx import stock

TARGETS = {"005930": "삼성전자", "000660": "SK하이닉스", "KOSPI": "코스피 전체"}
LOOKBACK_CAL_DAYS = 100   # 달력일 (약 60거래일 확보용)
OUT = os.environ.get("KR_OUT", "data")
KST = dt.timezone(dt.timedelta(hours=9))
COLS = {"기관합계": "inst", "기타법인": "corp", "개인": "indiv", "외국인합계": "frgn"}


def streak(vals):
    """마지막 값 기준 같은 부호 연속 일수 (+ 순매수 / - 순매도)"""
    if not vals or vals[-1] == 0:
        return 0
    sign = 1 if vals[-1] > 0 else -1
    n = 0
    for v in reversed(vals):
        if v * sign > 0:
            n += 1
        else:
            break
    return n * sign


def fetch(code, start, end):
    if code == "KOSPI":
        df = stock.get_market_trading_value_by_date(start, end, "KOSPI")
    else:
        df = stock.get_market_trading_value_by_date(start, end, code)
    if df is None or df.empty:
        raise RuntimeError("빈 결과")
    missing = [k for k in ("기관합계", "개인", "외국인합계") if k not in df.columns]
    if missing:
        raise RuntimeError(f"컬럼 누락 {missing} / 실제 {list(df.columns)}")
    rows = []
    for idx, r in df.tail(60).iterrows():
        row = {"date": idx.strftime("%Y%m%d")}
        for k, v in COLS.items():
            row[v] = int(r[k]) if k in df.columns else None
        rows.append(row)
    return rows


def main():
    if not (os.environ.get("KRX_ID") and os.environ.get("KRX_PW")):
        print("KRX_ID/KRX_PW 미설정"); return 2
    os.makedirs(OUT, exist_ok=True)
    now = dt.datetime.now(KST)
    end = now.strftime("%Y%m%d")
    start = (now - dt.timedelta(days=LOOKBACK_CAL_DAYS)).strftime("%Y%m%d")
    res = {"fetched_at_kst": now.isoformat(timespec="minutes"), "unit": "KRW 순매수 금액", "items": {}}
    ok = True
    for code, name in TARGETS.items():
        try:
            rows = fetch(code, start, end)
        except Exception as e:
            res["items"][code] = {"name": name, "error": str(e), "data_ok": 0}; ok = False; continue
        fr = [x["frgn"] for x in rows]; ins = [x["inst"] for x in rows]
        res["items"][code] = {
            "name": name, "last_date": rows[-1]["date"], "is_today": int(rows[-1]["date"] == end),
            "last": rows[-1],
            "frgn_5d": sum(fr[-5:]), "inst_5d": sum(ins[-5:]),
            "frgn_20d": sum(fr[-20:]), "inst_20d": sum(ins[-20:]),
            "frgn_streak": streak(fr), "inst_streak": streak(ins),
            "rows": len(rows), "data_ok": int(len(rows) >= 20),
        }
        with open(f"{OUT}/flows_{code}.csv", "w", encoding="utf-8") as f:
            f.write("date,inst,corp,indiv,frgn\n")
            for x in rows:
                f.write(",".join("" if x[k] is None else str(x[k]) for k in ("date", "inst", "corp", "indiv", "frgn")) + "\n")
    res["data_ok"] = int(ok)
    with open(f"{OUT}/flows_latest.json", "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=1)
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
