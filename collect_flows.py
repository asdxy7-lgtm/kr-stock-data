#!/usr/bin/env python3
# collect_flows.py v1.1 - KRX 수급·공매도·외국인보유·밸류·공식시세 수집
# 실행 위치: GitHub Actions (KRX_ID, KRX_PW = GitHub Secrets)
# v1.0: 투자자별 순매수(4구분) - 삼성전자 / SK하이닉스 / KOSPI 전체
# v1.1: (종목만) 투자자 세부구분, 공매도 현황, 외국인 보유·소진율, PER/PBR, KRX 공식 OHLCV 추가
#       추가 항목 실패는 extra_errors 에만 기록 (핵심 수급 성공이면 exit 0)
# 출력: data/flows_<code>.csv, data/<kind>_<code>.csv, data/flows_latest.json
import json, os, sys, datetime as dt

import pandas as pd
from pykrx import stock

VERSION = "1.1"
TARGETS = {"005930": "삼성전자", "000660": "SK하이닉스", "KOSPI": "코스피 전체"}
STOCKS = ("005930", "000660")
LOOKBACK_CAL_DAYS = 100   # 달력일 (약 60거래일)
OUT = os.environ.get("KR_OUT", "data")
KST = dt.timezone(dt.timedelta(hours=9))
COLS = {"기관합계": "inst", "기타법인": "corp", "개인": "indiv", "외국인합계": "frgn"}


def streak(vals):
    """마지막 값 기준 같은 부호 연속 일수 (+ 순매수 / - 순매도)"""
    vals = [v for v in vals if v is not None]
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


def num(v):
    try:
        if v is None or pd.isna(v):
            return None
        f = float(v)
        return int(f) if f.is_integer() else round(f, 4)
    except Exception:
        return None


def df_records(df, tail=60):
    """DataFrame -> [{date, <원본 컬럼명>: 값}] (컬럼명은 KRX 원문 유지)"""
    out = []
    for idx, r in df.tail(tail).iterrows():
        row = {"date": idx.strftime("%Y%m%d") if hasattr(idx, "strftime") else str(idx)}
        for c in df.columns:
            row[str(c)] = num(r[c])
        out.append(row)
    return out


def save_csv(df, kind, code):
    df.tail(60).to_csv(f"{OUT}/{kind}_{code}.csv", encoding="utf-8", index_label="date")


def last_valid(recs):
    """컬럼별 마지막 유효값(None·0 제외)과 그 날짜 (공매도 잔고 공시 지연 대응)"""
    out = {}
    if not recs:
        return out
    for k in recs[-1]:
        if k == "date":
            continue
        for r in reversed(recs):
            if r.get(k) not in (None, 0):
                out[k] = {"date": r["date"], "value": r[k]}
                break
    return out


# ---------- 핵심: 투자자별 순매수 4구분 (v1.0 동일) ----------
def fetch_core(code, start, end):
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


# ---------- 추가 항목 (종목만) ----------
def extra_detail(code, start, end, item):
    df = stock.get_market_trading_value_by_date(start, end, code, detail=True)
    if df is None or df.empty:
        raise RuntimeError("빈 결과")
    save_csv(df, "flows_detail", code)
    recs = df_records(df)
    cols = [str(c) for c in df.columns]
    item["detail_cols"] = cols
    item["detail_last"] = recs[-1]
    item["detail_5d"] = {c: num(df[c].tail(5).sum()) for c in df.columns}
    item["detail_20d"] = {c: num(df[c].tail(20).sum()) for c in df.columns}
    item["detail_streak"] = {str(c): streak([num(v) for v in df[c].tail(60)]) for c in df.columns}


def extra_short(code, start, end, item):
    df = stock.get_shorting_status_by_date(start, end, code)
    if df is None or df.empty:
        raise RuntimeError("빈 결과")
    save_csv(df, "short", code)
    recs = df_records(df)
    item["short_cols"] = [str(c) for c in df.columns]
    item["short_last"] = recs[-1]
    item["short_last_valid"] = last_valid(recs)   # 잔고는 공시 지연 가능
    item["short_5d_ago"] = recs[-6] if len(recs) >= 6 else None
    item["short_20d_ago"] = recs[-21] if len(recs) >= 21 else None


def extra_foreign(code, start, end, item):
    df = stock.get_exhaustion_rates_of_foreign_investment_by_date(start, end, code)
    if df is None or df.empty:
        raise RuntimeError("빈 결과")
    save_csv(df, "foreign", code)
    recs = df_records(df)
    item["foreign_cols"] = [str(c) for c in df.columns]
    item["foreign_last"] = recs[-1]
    item["foreign_5d_ago"] = recs[-6] if len(recs) >= 6 else None
    item["foreign_20d_ago"] = recs[-21] if len(recs) >= 21 else None


def extra_fund(code, start, end, item):
    df = stock.get_market_fundamental_by_date(start, end, code)
    if df is None or df.empty:
        raise RuntimeError("빈 결과")
    save_csv(df, "fund", code)
    recs = df_records(df)
    item["fund_cols"] = [str(c) for c in df.columns]
    item["fund_last"] = recs[-1]
    # 최근 60거래일 대비 위치 (0=최저, 100=최고)
    pos = {}
    for c in df.columns:
        s = df[c].tail(60).astype(float)
        lo, hi, v = s.min(), s.max(), s.iloc[-1]
        pos[str(c)] = None if hi == lo else round((v - lo) / (hi - lo) * 100, 1)
    item["fund_pos60"] = pos


def extra_ohlcv(code, start, end, item):
    df = stock.get_market_ohlcv_by_date(start, end, code)
    if df is None or df.empty:
        raise RuntimeError("빈 결과")
    save_csv(df, "ohlcv_krx", code)
    item["ohlcv_krx_cols"] = [str(c) for c in df.columns]
    item["ohlcv_krx_last"] = df_records(df)[-1]


EXTRAS = [("detail", extra_detail), ("short", extra_short), ("foreign", extra_foreign),
          ("fund", extra_fund), ("ohlcv_krx", extra_ohlcv)]


def main():
    if not (os.environ.get("KRX_ID") and os.environ.get("KRX_PW")):
        print("KRX_ID/KRX_PW 미설정"); return 2
    os.makedirs(OUT, exist_ok=True)
    now = dt.datetime.now(KST)
    end = now.strftime("%Y%m%d")
    start = (now - dt.timedelta(days=LOOKBACK_CAL_DAYS)).strftime("%Y%m%d")
    res = {"version": VERSION, "fetched_at_kst": now.isoformat(timespec="minutes"),
           "unit": "순매수·거래대금 KRW / 거래량·잔고수량 주", "items": {}}
    ok = True
    for code, name in TARGETS.items():
        try:
            rows = fetch_core(code, start, end)
        except Exception as e:
            res["items"][code] = {"name": name, "error": str(e), "data_ok": 0}; ok = False; continue
        fr = [x["frgn"] for x in rows]; ins = [x["inst"] for x in rows]
        item = {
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
        if code in STOCKS:
            errs, done = {}, []
            for kind, fn in EXTRAS:
                try:
                    fn(code, start, end, item); done.append(kind)
                except Exception as e:
                    errs[kind] = f"{type(e).__name__}: {e}"[:300]
            item["extras_ok"] = done
            item["extra_errors"] = errs
        res["items"][code] = item
    res["data_ok"] = int(ok)
    with open(f"{OUT}/flows_latest.json", "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=1)
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
