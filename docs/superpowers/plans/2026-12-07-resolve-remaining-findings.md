# 남은 감사·리뷰 발견 해결 (2026-12-07)

**완료 기준:** `AUDIT_MASTER.md` §5 와 `docs/code_reviews/` 의 미해결 발견 전부가 아래 원장에서
`fixed`(병합된 PR 번호) · `wontfix`(사유) · `blocked`(무엇이 있어야 풀리는가) 중 하나로 닫히고,
각 수정 PR 이 GitHub CI 녹색으로 병합된다. 로컬 pytest·lint·빌드는 돌리지 않는다(공유 머신 지침) —
검증은 CI 와 정적 교차 검토다.

## 원칙

- 고칠 때마다 같은 종류가 다시 생기지 않게 테스트를 남긴다(전역 규칙: 근본 원인 + 재발 방지 장치).
- 벤더 실측이 필요한 의심(통화·주식분할·FMP 공매도 날짜)은 CLAUDE.md §4 에 따라 추측으로 고치지 않는다
  → `blocked`(Sharadar 구독 해지로 지금은 실계정 확인 불가).
- 구 VAA 의 OU 결함 2건은 테스트가 현 동작을 고정한다 — 사용자 확인 전에는 `blocked`.
- 수치가 바뀌는 수정(E안에 닿는 것)은 README 의 "재측정 대기" 주석과 CHANGELOG 에 적는다. 재측정은
  로컬 연산이 허락될 때 순차 walk-forward 로 한다.

## 원장

원장 본문: [`2026-12-07-findings-ledger.md`](2026-12-07-findings-ledger.md)
