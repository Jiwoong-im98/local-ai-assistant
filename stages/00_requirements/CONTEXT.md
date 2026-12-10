# 00_requirements — 명세서를 PRD(무엇을·왜)와 TRD(어떻게)로 나눈다

## Inputs
- Reference (every run): ../../_config/spec.md
- Reference (every run): ../../_config/hardware.md
- Reference (every run): ../../_config/conventions.md
- Reference (this stage): references/

## Do NOT load
- stages/01_*, stages/02_*, stages/03_*, stages/04_*, stages/05_*, stages/06_*, stages/07_*, stages/08_*

## Process
1. PRD: 목표, 사용자·시나리오, 범위(Must/Should/Later), 비목표, 기능 요구사항(FR-ID + 수용 기준),
   비기능 요구사항(NFR-ID + 목표치, 실측 전에는 "가설"로 표시), 위험, 미결 사항.
2. TRD: 아키텍처, 모듈 인터페이스, 데이터 흐름·상태, 스레드 모델, LLM·DB·Tool·보안 설계,
   오류 처리, 설정, 테스트·측정 방법, 의존성과 대안, 결정 기록(ADR).
   Phase 1~2는 구현 가능한 수준으로 상세히, Phase 3~8은 인터페이스 수준으로 쓴다.
3. 명세서에 없는 내용은 "제안"으로 표시한다. 확정은 사람이 한다.
4. 이후 스테이지는 진입 시 TRD 해당 절을 구체화하고, 변경은 TRD 변경 이력에 남긴다.

## Outputs
- prd.md -> output/
- trd.md -> output/
- check.md -> output/

## Check
- PRD의 모든 Must FR에 수용 기준이 있고, TRD가 Phase 1~2 인터페이스를 정의하며, 사람이 승인하면 pass.
