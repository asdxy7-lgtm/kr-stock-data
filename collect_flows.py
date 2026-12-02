#!/usr/bin/env python3
# collect_flows.py v1.3.1 - KRX 수급·공매도·외국인보유·밸류·공식시세 + K200 선물 수집
# 실행 위치: GitHub Actions (KRX_ID, KRX_PW = GitHub Secrets)
# v1.0: 투자자별 순매수(4구분) - 삼성전자 / SK하이닉스 / KOSPI 전체
# v1.1: (종목만) 투자자 세부구분, 공매도 현황, 외국인 보유·소진율, PER/PBR, KRX 공식 OHLCV 추가
#       추가 항목 실패는 extra_errors 에만 기록 (핵심 수급 성공이면 exit 0)
# v1.2: K200 선물(KRDRVFUK2I) 일별 시세 누적(data/k200_fut.csv: 세션별 최다거래 종목, 미결제약정·정산가·현물가 포함)
#       + 코스피200 지수(KRX 1028) 일봉. 실패는 res["K200"]["errors"] 에만 기록
# v1.3: pykrx는 import 시점에 KRX 로그인 → 로그인 응답 비정상(JSONDecodeError)으로 import 자체가 실패한 사례(12/1 16:40)
#       → import를 함수로 옮겨 최대 3회 재시도(60·120초 대기), 최종 실패 시 data/collect_status.json에 사유 기록
#       (기존 flows_latest.json은 보존). 성공 시에도 status 기록
# v1.3.1: 장중 실행 시 KRX가 당일 미확정(장중) 값을 반환함을 확인(12/2 11:03 수동 실행: KOSPI 수급·K200 선물 당일 행)
#       → KST 16:00 이전 실행이면 조회 종료일을 전 영업일로 제한(16:00 = 선물 주간장 15:45 마감 후, 임의값)
# 출력: data/flows_<code>.csv, data/<kind>_<code>.csv, data/flows_latest.json
import json, os, sys, datetime as dt

import pandas as pd
import time, traceback

stock = None   # load_pykrx()에서 채움

VERSION = "1.3.1"
CUTOFF_HOUR = 16   # 이 시각(KST) 이전 실행이면 당일 데이터 제외 (임의값)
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


# ---------- K200 선물 / 지수 (v1.2) ----------
FUT_PROD = "KRDRVFUK2I"
FUT_COLS = {"TDD_OPNPRC": "open", "TDD_HGPRC": "high", "TDD_LWPRC": "low", "TDD_CLSPRC": "close",
            "SPOT_PRC": "spot", "SETL_PRC": "settle", "ACC_TRDVOL": "vol", "ACC_OPNINT_QTY": "oi"}
FUT_KEYS = ["date", "session", "code", "name"] + list(FUT_COLS.values())
FUT_CSV = "k200_fut.csv"


def tofloat(v):
    try:
        s = str(v).replace(",", "").strip()
        return None if s in ("", "-") else float(s)
    except Exception:
        return None


def k200_fut_day(date):
    """해당 일자 K200 선물 중 세션별(주간/야간) 거래량 최대 종목 1개씩"""
    from pykrx.website.krx.future.core import 전종목시세
    raw = 전종목시세().fetch(date, FUT_PROD)
    if raw is None or raw.empty:
        return []
    best = {}
    for _, r in raw.iterrows():
        nm = str(r.get("ISU_NM", ""))
        if " F " not in nm:   # 스프레드(SP)·기타 제외
            continue
        sess = "night" if "야간" in nm else "day"
        row = {"date": date, "session": sess, "code": str(r.get("ISU_SRT_CD", "")), "name": nm}
        for k, v in FUT_COLS.items():
            row[v] = tofloat(r.get(k))
        if not row["vol"]:
            continue
        if sess not in best or row["vol"] > best[sess]["vol"]:
            best[sess] = row
    return list(best.values())


def k200_collect(trade_dates, start, end):
    out = {"errors": {}}
    path = f"{OUT}/{FUT_CSV}"
    rows = []
    if os.path.exists(path):
        old = pd.read_csv(path, dtype={"date": str, "code": str})
        rows = old.astype(object).where(pd.notna(old), None).to_dict("records")   # NaN -> None
    have = {r["date"] for r in rows}
    want = trade_dates[-60:]
    refetch = set(want[-2:])                       # 최근 2일은 확정치로 재수집
    todo = [d for d in want if d not in have or d in refetch]
    fetched, fails = 0, []
    for d in todo:
        try:
            new = k200_fut_day(d)
            rows = [r for r in rows if r["date"] != d] + new
            fetched += 1
        except Exception as e:
            fails.append(f"{d}: {type(e).__name__}: {e}"[:200])
    if fails:
        out["errors"]["fut_fetch"] = fails[:5]
    rows = sorted([r for r in rows if r["date"] in set(want)], key=lambda r: (r["date"], r["session"]))
    if rows:
        pd.DataFrame(rows)[FUT_KEYS].to_csv(path, index=False, encoding="utf-8")
    out["fut_fetched_days"] = fetched
    day = [r for r in rows if r["session"] == "day"]
    night = [r for r in rows if r["session"] == "night"]
    if day:
        last = day[-1]
        out["fut_day_last"] = last
        out["fut_day_prev"] = day[-2] if len(day) >= 2 else None
        if last.get("close") and last.get("spot"):
            out["basis"] = round(last["close"] - last["spot"], 2)
        def oi_chg(n):   # 같은 종목코드일 때만 비교 (월물 교체 시 None)
            if len(day) <= n:
                return None
            a, b = day[-1], day[-1 - n]
            if a.get("oi") is None or b.get("oi") is None or a["code"] != b["code"]:
                return None
            return a["oi"] - b["oi"]
        out["oi_chg_1d"], out["oi_chg_5d"] = oi_chg(1), oi_chg(5)
        out["roll_in_20d"] = int(len({r["code"] for r in day[-20:]}) > 1)
        cl = [r["close"] for r in day[-20:] if r.get("close")]
        out["fut_hi20"] = max(r["high"] for r in day[-20:] if r.get("high"))
        out["fut_lo20"] = min(r["low"] for r in day[-20:] if r.get("low"))
        out["fut_hi5"] = max(r["high"] for r in day[-5:] if r.get("high"))
        out["fut_lo5"] = min(r["low"] for r in day[-5:] if r.get("low"))
        out["fut_sma20"] = round(sum(cl) / len(cl), 2) if len(cl) == 20 else None
        out["fut_day_rows"] = len(day)
        out["is_today"] = int(last["date"] == end)
    out["fut_night_last"] = night[-1] if night else None
    out["night_rows"] = len(night)
    try:
        df = stock.get_index_ohlcv_by_date(start, end, "1028")
        if df is None or df.empty:
            raise RuntimeError("빈 결과")
        df.tail(60).to_csv(f"{OUT}/k200_index.csv", encoding="utf-8", index_label="date")
        out["index_cols"] = [str(c) for c in df.columns]
        out["index_last"] = df_records(df)[-1]
    except Exception as e:
        out["errors"]["index"] = f"{type(e).__name__}: {e}"[:300]
    out["data_ok"] = int(bool(day) and day[-1]["date"] == want[-1])   # 과거일 실패는 errors 경고만
    return out


EXTRAS = [("detail", extra_detail), ("short", extra_short), ("foreign", extra_foreign),
          ("fund", extra_fund), ("ohlcv_krx", extra_ohlcv)]


def write_status(ok, msg, attempts):
    os.makedirs(OUT, exist_ok=True)
    st = {"version": VERSION, "run_kst": dt.datetime.now(KST).isoformat(timespec="minutes"),
          "ok": int(ok), "attempts": attempts, "message": msg[:500]}
    with open(f"{OUT}/collect_status.json", "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, indent=1)


def load_pykrx(max_try=3):
    """pykrx import(=KRX 로그인) 재시도. 실패 시 부분 import된 모듈 제거 후 대기"""
    global stock
    last = ""
    for i in range(1, max_try + 1):
        try:
            from pykrx import stock as _s
            stock = _s
            return i, ""
        except Exception as e:
            last = f"{type(e).__name__}: {e}"
            print(f"[load_pykrx] 시도 {i}/{max_try} 실패: {last}")
            for m in [m for m in list(sys.modules) if m == "pykrx" or m.startswith("pykrx.")]:
                del sys.modules[m]
            if i < max_try:
                time.sleep(60 * i)
    return max_try, last


def main():
    if not (os.environ.get("KRX_ID") and os.environ.get("KRX_PW")):
        print("KRX_ID/KRX_PW 미설정"); write_status(False, "KRX_ID/KRX_PW 미설정", 0); return 2
    os.makedirs(OUT, exist_ok=True)
    tries, err = load_pykrx()
    if stock is None:
        write_status(False, f"pykrx import/KRX 로그인 실패: {err}", tries)
        return 1
    now = dt.datetime.now(KST)
    end_dt = now if now.hour >= CUTOFF_HOUR else now - dt.timedelta(days=1)
    while end_dt.weekday() >= 5:            # 주말 → 금요일 (공휴일은 KRX 응답에 행이 없어 자연 제외)
        end_dt -= dt.timedelta(days=1)
    end = end_dt.strftime("%Y%m%d")
    start = (now - dt.timedelta(days=LOOKBACK_CAL_DAYS)).strftime("%Y%m%d")
    res = {"version": VERSION, "fetched_at_kst": now.isoformat(timespec="minutes"), "end_date": end,
           "intraday_excluded": int(now.hour < CUTOFF_HOUR),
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
    if os.path.exists(f"{OUT}/flows_KOSPI.csv"):
        tdates = pd.read_csv(f"{OUT}/flows_KOSPI.csv", dtype={"date": str})["date"].tolist()
        try:
            res["K200"] = k200_collect(tdates, start, end)
        except Exception as e:
            res["K200"] = {"errors": {"k200": f"{type(e).__name__}: {e}"[:300]}, "data_ok": 0}
    res["data_ok"] = int(ok)
    with open(f"{OUT}/flows_latest.json", "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=1)
    write_status(ok, "정상" if ok else "핵심 수급 일부 실패(items.error 확인)", tries)
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return 0 if ok else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except Exception as e:
        traceback.print_exc()
        write_status(False, f"예외: {type(e).__name__}: {e}", -1)
        sys.exit(1)
