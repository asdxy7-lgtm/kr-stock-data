# kr-stock-data
- collect_flows.py: KRX 투자자별 순매수(금액) 수집 → data/flows_*.csv, data/flows_latest.json
- .github/workflows/collect.yml: 평일 16:40 KST 자동 실행 + 수동 실행
- Secrets 필요: KRX_ID, KRX_PW (KRX 정보데이터시스템 일반 회원)
