# 남은 감사·리뷰 발견 해결 (2026-12-07)

**완료 기준:** `AUDIT_MASTER.md` §5 와 `docs/code_reviews/` 의 미해결 발견 전부가 아래 원장에서
`fixed`(병합된 PR 번호) · `wontfix`(사유) · `blocked`(무엇이 있어야 풀리는가) 중 하나로 닫히고,
각 수정 PR 이 GitHub CI 녹색으로 병합된다. 로컬 pytest·lint·빌드는 돌리지 않는다(공유 머신 지침) —
검증은 CI 와 정적 교차 검토다.

## 상태 — 완료 (2026-12-07)

- 원장 318행이 모두 닫혔다: fixed 280 · no-longer-applies 3 · wontfix 12 · blocked 23.
  `no-longer-applies` 는 착수 시점에 이미 다른 PR 이 해소해 둔 행이다(사유를 원장에 적었다).
- 수정 그룹 PR (각각 CI 녹색에서 병합):

  | 그룹 | PR | 이슈 |
  |---|---|---|
  | G-repo | #103 | #99 |
  | G-after-PIT c (유니버스) | #104 | #93 |
  | G-portfolio | #105 | #91 |
  | G-ingest | #106 | #94 |
  | G-lib-b | #107 | #96 |
  | G-after-PIT a (DSL) | #108 | #93 |
  | G-taa | #109 | #97 |
  | G-research | #110 | #92 |
  | G-store | #111 | #94 |
  | G-engine | #113 | #91 |
  | G-shared | #114 | #97 |
  | G-lib-a | #115 | #96 |
  | G-optimize | #116 | #91 |
  | G-legacy | #117 | #97 |
  | G-cli | #118 | #95 |
  | G-after-PIT b (파이프라인) | #119 | #93 |

  그 전에 #86(감사 Critical·High), #88(죽은 코드), #89(PIT 꼬리·Altman TTM), #90(CI), #102(설정 스키마)가
  일부 행을 먼저 닫았다.
- **남은 blocked 23** — 풀리는 조건별 목록은 원장 §3. 요약하면 벤더 실계정(VP-5 통화, EX-1 분할,
  SC-8·PR-1·UF-3 조정 기준, SH-10, FMP-4 공매도 날짜, SF2 재적재), 사용자 결정(D-1 FMP 모듈과 그 뒤
  6건, EXP-2, 3-K OU 결함 2건, D-4·D-5 삭제, `vaa` extra), 재측정(EN-3, CM-4), 실스토어 조회(SEC-1).
- **남은 일**: 게시 수치 재측정 [#100](https://github.com/younghwan91/portfolio-research/issues/100) —
  로컬 순차 walk-forward 가 필요해 이번 라운드에서는 돌리지 않았다. 수치를 바꾸는 수정은 README·README.ko
  의 재측정 대기 주석과 `CHANGELOG.md` 에 적었다.

## 원칙

- 고칠 때마다 같은 종류가 다시 생기지 않게 테스트를 남긴다(전역 규칙: 근본 원인 + 재발 방지 장치).
- 벤더 실측이 필요한 의심(통화·주식분할·FMP 공매도 날짜)은 CLAUDE.md §4 에 따라 추측으로 고치지 않는다
  → `blocked`(Sharadar 구독 해지로 지금은 실계정 확인 불가).
- 구 VAA 의 OU 결함 2건은 테스트가 현 동작을 고정한다 — 사용자 확인 전에는 `blocked`.
- 수치가 바뀌는 수정(E안에 닿는 것)은 README 의 "재측정 대기" 주석과 CHANGELOG 에 적는다. 재측정은
  로컬 연산이 허락될 때 순차 walk-forward 로 한다.

## 원장

원장 본문: [`2026-12-07-findings-ledger.md`](2026-12-07-findings-ledger.md)
