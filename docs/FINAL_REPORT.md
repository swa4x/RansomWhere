# RansomWhere 복합 복구 엔진 — 최종 보고서

작성 기준일 2026-12-14
코드: 12월 11일에 받은 `RansomWhere-main` + 추가 모듈 (`RansomWhere-main_combined.zip`)
수치: 원본 100개(H001~H100), 팀 실행 설정 13개, **무해 재현 실측** (12월 14일 실행, 오류 0)

## 1. 요약

**쉬운 설명.** HWPX 는 서랍장이다. 랜섬웨어가 군데군데 먹물을 뿌리면, 팀 main 은 이름표(로컬 헤더)와 맨 아래 목록표(Central Directory)로 서랍을 찾아 **먹물 앞쪽**까지 꺼낸다. 여기에 ① 먹물 **뒤쪽**에 남은 글을 다시 읽는 기능(DEFLATE 부분 복구)과 ② 건진 것을 새 서랍장에 담는 기능(재조립)을 얹었다. 못 읽은 글자는 지어내지 않고 `□` 로 남긴다.

| 질문 | 답 |
|---|---|
| 복원율이 올랐나 | 완성된 글자 요소 기준으로는 **어느 설정도 늘지 않았다.** 문자 조각까지 세면 5개 설정에서 늘었다 (Rhysida 합산 37.20 → 51.22%, Royal 10.61 → 15.41%) |
| 얼마나 넓게 효과가 있나 | 100개 중 **1~6개 문서**에 몰려 있다. 문서 평균으로는 최대 +2.09%p |
| 잘못 건진 글자 | 요소 0건, 원본에 없는 조각 0자. 본문이 아닌 다른 XML 의 글자 2,446자(별도 집계) |
| 재조립 | 13개 설정 모두 ZIP·XML 검사 100% 통과. 한글 2022 에서 재조립본 3개를 직접 열어 확인 |
| 가장 큰 한계 | 서식(header.xml)은 0~9% 문서에서만 얻는다. 조각은 본문 위치에 넣지 못하고 부록에 싣는다 |

## 2. 구조

```
피해 문서
 → [팀] identify            패밀리 판별, 암호화 구간 (11개 패밀리)
 → [팀] detector.judge      로컬 헤더 엔트리 + 목차로만 찾은 엔트리
 → [팀] extractor.extract   정상은 전체, 부분손상은 앞부분                    ← 기존 main (변경 없음)
 → [추가] engine.recover    손상 구간 뒤쪽을 재동기화로 더 읽음 (DEFLATE 부분 복구)
                            목차 끝 표시(EOCD)가 깨진 문서는 목차 레코드를 서명으로 찾아 보완
                            구간을 모르는 문서는 엔트리 내부 탐색으로 구간을 스스로 계산
 → [추가] rebuild.rebuild   Strict(확인된 것만) / Extended(뒤쪽에서 읽힌 글을 부록으로)
```

등급: `Complete`(CRC-32 확인) / `Partial`(앞부분) / `Resync`(손상 뒤, 완성된 글자 요소) / `Fragment`(문자 조각) / `Unknown`.

## 3. 이번에 고친 것 (12월 13~14일)

| 항목 | 전 | 후 |
|---|---|---|
| 부록이 문장으로 안 읽힘 | 조각을 한 줄에 하나씩 실음 | 읽힌 순서대로 이은 글. 못 읽은 자리는 `□` |
| 떠돌이 블록 탐색 | 기본 켜짐. 문서당 최대 59.6초, 4자 오류 | **기본 꺼짐**(선택 기능). 최종 수치에서 제외 |
| 처리 시간 최대 | 67초 | **1.9초** (문서당 중앙값 1.5~34.6 ms) |
| 재조립본 용량 | 이미지를 모두 무압축 → H095 가 15.4 MB (원본 5.8 MB) | 원래 저장 방식을 따름 → 0.98 MB |
| 평가: 재조립본 본문 비율 | 본문이 100개 넘는 문서에서 낮게 계산 | 본문마다 따로 맞춤 |
| 평가: 부록의 "원본에 없는 글자" | 이은 글의 표시용 공백 때문에 잘못 셈 | 공백·태그를 걷어낸 원문과 대조 |
| 표·그래프의 Agenda 이름 | 두 설정이 같은 이름 | 실행 이름으로 구분 |
| 옛 보고서 | 표시 없음 | 맨 위에 "수치는 옛 세트 기준" 안내 |

떠돌이 블록 탐색을 끈 영향: Agenda 두 설정의 조각 증가(841자, 10,837자)와 Medusa 의 일부(2,086자)가 최종 수치에서 빠졌다. 켜면 다시 얻을 수 있지만(`use_orphan=True`), 이득이 합산 +0.05~0.71%p 인 데 비해 시간이 너무 든다.

## 4. 결과

### 4-1. 본문 복구율

"기존" = 현재 팀 main. "조각 포함" = 기존 + 순서가 맞는 문자 조각(**별도 지표. 팀 기존 지표와 더하지 말 것**).

| 설정 | 문서 평균: 기존 → 조각 포함 | 글자 합산: 기존 → 조각 포함 | 늘어난 문서 | 추가 조각 글자 |
|---|---|---|---|---|
| rhysida | 31.74 → 33.83% | 37.20 → 51.22% | 6 | 214,364 |
| royal | 5.85 → 6.12% | 10.61 → 15.41% | 1 | 73,389 |
| play_alternate | 16.66 → 16.77% | 34.05 → 35.01% | 2 | 14,676 |
| medusa_v4 | 73.87 → 74.17% | 91.94 → 92.62% | 5 | 10,384 |
| blackmatter | 37.54 → 37.61% | 70.30 → 70.55% | 1 | 3,839 |
| akira (Small 63개 / Large 37개) | 45.01% / 77.05% (변화 없음) | 49.08% / 77.11% | 0 | 0 |
| darkside | 39.60% (변화 없음) | 74.36% | 0 | 0 |
| hyflock, lockbit2 | 86.00% (변화 없음) | 99.61% | 0 | 0 |
| play_firstlast | 2.61% (변화 없음) | 20.41% | 0 | 0 |
| blackcat | 2.03% (변화 없음) | 13.44% | 0 | 0 |
| agenda_n1p1 / agenda_n10p5 | 0.19% / 0.01% (변화 없음) | 2.21% / 0.15% | 0 | 0 |

- 완성된 글자 요소 기준 증가는 전 설정 0이다. 재시작 지점보다 앞에 나온 `<hp:t>` 태그를 읽지 못해, 글자는 읽혀도 "요소가 완성됐다"고 증명하지 못한다.
- Rhysida 증가의 약 74% 가 문서 1개(H095), Royal 은 문서 1개가 전부다.
- 크기별: Rhysida·Royal·PLAY Alternate·BlackMatter 는 1 MiB 이상 문서에서만(예: Rhysida 63.48 → 67.65%), Medusa 는 1 MiB 미만에서만(47.75 → 48.34%) 늘었다.
- 일반 ZIP 도구 기준선(Python zipfile): Medusa·PLAY first/last·Agenda 2종은 0%, 나머지는 기존 main 과 같거나 조금 낮다.

### 4-2. 어느 기술이 일했나

| 설정 | 목차(CD)를 빼면 | 재동기화를 빼면 |
|---|---|---|
| rhysida | −14.02%p | −14.02%p |
| royal | −4.80%p | −4.80%p |
| play_alternate | −0.96%p | −0.96%p |
| blackmatter | −0.25%p | −0.25%p |
| medusa_v4 | 0 | −0.68%p |

Rhysida·Royal·PLAY Alternate·BlackMatter 는 둘 중 하나만 빼도 증가분이 전부 사라진다(결합 효과). Medusa 는 재동기화만으로 늘어난다.

### 4-3. 조각의 품질 (조각이 나온 15개 문서)

| 설정 | 문서 | 조각 수 | 조각 길이 중앙값 | 10자 이상 조각에 든 글자 | 20자 이상 | 이은 글 100자당 `□` |
|---|---|---|---|---|---|---|
| rhysida | 6 | 7,744 | 13자 | 91.7% | 79.6% | 3.4개 |
| royal | 1 | 7,590 | 7자 | 58.8% | 24.3% | 9.1개 |
| play_alternate | 2 | 1,619 | 7자 | 55.3% | 23.6% | 9.5개 |
| medusa_v4 | 5 | 1,037 | 7자 | 60.0% | 25.9% | 8.9개 |
| blackmatter | 1 | 314 | 8자 | 71.6% | 38.7% | 6.9개 |
| 전체 | 15 | 18,304 | 9자 | 81.2% | 62.0% | 5.3개 |

Rhysida 는 문장 단위로 읽히는 조각이 대부분이다. 나머지 설정은 조각이 짧고 `□` 가 많아 읽기 어렵다. "조각 글자 수"만으로 복구 품질을 말하면 안 된다.

**부록의 줄바꿈 추정.** 이웃한 조각 15,677쌍을 원본 문단과 대조했다. 현재 기준(간격 120 B)에서 같은 문단으로 이은 쌍의 99.3% 가 실제로 같은 문단이었고, 문단을 나눈 쌍의 90.0% 가 실제로 다른 문단이었다(전체 95.6%). 기준을 200 B 로 바꿔도 95.8% 로 거의 같아 120 B 를 유지했다.

### 4-4. 재조립

| 설정 | ZIP·XML 통과 | 피해 문서 본문으로 재조립 | 미리보기만 실음 | Strict 본문 글자(평균) | 원본에 없는 글자 | 이미지 유지 | header.xml 확보 |
|---|---|---|---|---|---|---|---|
| hyflock, lockbit2 | 100% | 86 | 14 | 86.00% | 0 | 99.43% | 9% |
| medusa_v4 | 100% | 77 | 16 | 73.48% | 0 | 91.97% | 9% |
| akira Small / Large | 100% | 30 / 29 | 18 / 0 | 45.01 / 77.03% | 0 | 39.38 / 51.17% | 1.59 / 8.11% |
| darkside | 100% | 41 | 0 | 39.60% | 0 | 79.24% | 5% |
| blackmatter | 100% | 39 | 1 | 37.54% | 0 | 68.21% | 2% |
| rhysida | 100% | 34 | 6 | 31.74% | 0 | 30.71% | 1% |
| play_alternate | 100% | 21 | 2 | 16.65% | 0 | 33.60% | 1% |
| royal | 100% | 7 | 1 | 5.85% | 0 | 28.34% | 0% |
| blackcat, play_firstlast, agenda 2종 | 100% | 1~3 | 0 | 0.01~2.61% | 0 | 1.19~53.79% | 0~1% |

Extended 본 부록에 실린 글자 중 원본에 없는 글자는 전 설정 0자다(공백·태그를 걷어낸 원문과 대조).

### 4-5. 한글 2022 에서 직접 열어 본 결과

| 재조립본 | 내용 | 결과 |
|---|---|---|
| H095 (Rhysida) Extended | 미리보기 글 + 부록(이은 글) 107쪽 | 오류 창 없이 열림. 부록이 문장으로 읽힘 |
| H095 (Rhysida) Strict | 미리보기 글 1쪽 | 열림 |
| H033 (Medusa 패턴, 구간 자체 계산) Strict | 피해 문서의 본문(표지·차례) | 열림. 본문이 보임 |

- 확인한 것은 이 3개뿐이다. 나머지 재조립본은 자동 구조 검사만 했다.
- **이미지가 화면에 보이는지는 확인하지 못했다.** H095 는 이미지 18개가 파일 안에 들어 있지만, 본문을 못 건져 그 이미지를 가리키는 자리가 없어서 문서에 나타나지 않는다. H033 은 이미지가 복구되지 않아 빈 그림 틀이 보였다.
- 서식은 빈 틀의 것을 쓰므로 원본과 모양이 다르다.

### 4-6. 손상 구간 자체 계산 (12월 11일 실행, 5개 설정, 난수 바이트로 덮음, 조각 포함 합산)

| 설정 | 구간을 알 때 | 스스로 계산 | 구간 모름(CRC 만) |
|---|---|---|---|
| rhysida | 51.24% | 51.24% | 37.20% |
| royal | 15.41% | 15.41% | 10.61% |
| play_alternate | 35.01% | 35.01% | 34.02% |
| akira | 72.37% | 72.37% | 72.29% |
| medusa_v4 | 92.62% | 91.92% | 91.61% |

오추출 0자, 놓친 손상 0 B. 팀 main 이 11개 패밀리를 푸터로 판별하므로 이 기능은 구간을 못 정하는 문서용 보조 기능이다.

### 4-7. 테스트와 처리 시간

- 테스트 161개 실행, 151 통과, 10 건너뜀(팀 기존 skip), 실패 0. 추가한 테스트는 38개다.
- 엔진 처리 시간(문서 1개, 2개 동시 실행 중 측정): 평균 5~95 ms, 최대 1.9초. 재조립은 별도.

## 5. 말할 수 있는 것 / 없는 것

**말할 수 있다**
- HWPX 에 대해 목차 탐색 + DEFLATE 부분 복구 + 재조립을 하나의 흐름으로 구현했고, 한글 2022 에서 재조립본이 열리는 것을 3건 확인했다.
- 헤더를 잃었거나 중간이 손상된 본문의 뒤쪽에서, 기존 방식이 0자였던 글자를 추가로 건진다 (Rhysida 6개 문서, 214,364자).
- 확인된 것(CRC)과 추정된 것(조각)을 등급으로 구분하고, 못 읽은 자리는 `□` 로 남긴다. 요소 오추출 0건.
- 목차와 재동기화는 함께 써야 효과가 난다(하나만 빼면 Rhysida 증가분이 0).

**말할 수 없다**
- "복원율이 크게 올랐다" — 요소 기준 0, 조각 포함 문서 평균 최대 +2.09%p, 소수 문서에 집중.
- "문서가 원래대로 복원된다" — 조각은 부록에 실리고, 서식·표·이미지 배치는 복구되지 않는다.
- "실제 랜섬웨어 피해 파일로 검증했다" — 무해 재현이다.
- "재동기화·목차 활용은 우리가 처음" — 선행 기술(Brown DFRWS 2011, White Phoenix, ZIP 규격)의 적용이다.

## 6. 남은 일

1. **팀 `sim_*` 피해 문서로 재측정.** 지금 수치는 전부 무해 재현이다. `python run_all.py` 가 실행마다 `evaluate_engine.py --victims dataset/sim_<설정>` 을 돌려 판별까지 포함한 값을 `report.html` 의 "1-3. 복합 복구" 표로 낸다. (이 작업 환경에는 원본 100개와 `sim_*` 폴더가 없어 값은 아직 없다.)
2. **팀 공식 원본 세트 확정.** 12월 7일의 옛 세트와 결과가 크게 달랐다(예: Medusa 에서 조각이 나온 문서 23개 → 5개). 세트를 하나로 통일해야 한다.
3. 한글 열람 확인을 더 많은 재조립본으로 넓히기, 이미지가 보이는 사례 확인.
4. 본문을 못 건진 문서에서 복구한 이미지를 문서에 보이게 하는 방법 검토(지금은 파일 안에만 들어 있다).
5. 손상 구간 자체 계산은 12월 11일 이후 다시 재지 않았다. 엔진 수정이 영향을 주지 않는 경로지만 재확인이 필요하다.

## 7. 실행 (프로젝트 루트, PowerShell 에서는 `python`)

```bash
python3 app.py --rebuild                                        # input 폴더 전체 → output/<이름>/rebuild/
python3 modules/m3_recovery/recover_document.py <피해문서.hwpx> --out recovered
python3 tests/test_engine.py && python3 tests/test_probe.py && python3 tests/test_deflate_family.py

python3 modules/m4_evaluation/evaluate_engine.py --originals dataset/originals --jobs 4
python3 modules/m4_evaluation/evaluate_engine.py --originals dataset/originals --victims dataset/sim_rhysida --jobs 4
python3 modules/m4_evaluation/evaluate_flow.py --originals dataset/originals --jobs 4
python3 modules/m4_evaluation/summarize_engine.py && python3 modules/m4_evaluation/plot_engine.py
```

결과: `results/evaluation/engine/` — `docs_<설정>.csv`, `engine_family.csv`, `engine_size_groups.csv`, `engine_contribution.csv`, `engine_rebuild.csv`, `flow_fragments.csv`, `flow_threshold.csv`, `charts/`.
VS Code 에서 먼저 볼 파일: `modules/m3_recovery/engine.py` 의 `recover`, `modules/m3_recovery/rebuild.py` 의 `rebuild`.

## 8. 파일

| 파일 | 구분 |
|---|---|
| `modules/common/*`, `m2_detector/detector.py`, `m3_recovery/extractor.py`, `patterns/*`, `m1_simulator/*`, 팀 평가·테스트 | 변경 없음 |
| `app.py` (`--rebuild` 옵션), `README.md` (안내 한 단락) | 추가만 |
| `m3_recovery/deflate_resync.py`, `engine.py`, `damage_probe.py`, `rebuild.py`, `recover_document.py`, `blank_template.hwpx` | 추가 |
| `m4_evaluation/evaluate_engine.py`, `evaluate_flow.py`, `evaluate_probe.py`, `evaluate_family_deflate.py`, `summarize_engine.py`, `plot_engine.py`, `make_samples.py`, `baseline_infozip.py` | 추가 |
| `tests/test_deflate_family.py`, `test_engine.py`, `test_probe.py` | 추가 (38개) |

관련 문서: `COMBINED_RECOVERY.md`(구조와 통합 방식), `PROBE_RECOVERY_REPORT.md`(손상 구간 자체 계산의 방법), `ENGINE_RESEARCH_REPORT.md`(기술 조사·안전성. 수치는 옛 세트 기준).
