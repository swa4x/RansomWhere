# RansomWhere 복구 엔진 고도화 및 복합 복구 기술 연구 — 최종 보고서

> **주의 (2026-12-14).** 이 문서의 수치는 12월 7일 이전의 옛 원본 세트와 이전 통합본에서 잰 것입니다. 현재 수치는 `FINAL_REPORT.md` 를 보세요. 방법·기술 조사·한계 설명은 그대로 유효합니다.

작성 기준일 2026-12-07 · 대상: 팀 통합본(모으기) + Akira·PLAY 패턴 · 원본 HWPX 100개

## 0. 한 장 요약

**쉬운 설명.** 책(HWPX)이 군데군데 먹물로 칠해졌다고 하자. 지금까지는 "각 장 첫 쪽의 제목표(로컬 헤더)"가 멀쩡한 장만 읽었다. 이번에는 책 맨 뒤의 **차례(Central Directory)** 를 보고, 제목표가 지워진 장도 "몇 쪽부터 몇 쪽까지"인지 알아내서 읽었다. 그리고 먹물 뒤쪽은 **암호 해독표(허프만 표)를 다시 맞춰** 읽을 수 있는 글자만 건졌다. 못 읽은 글자는 지어내지 않고 "못 읽음"으로 남겼다.

**결과 (전부 실측, 원본은 채점에만 사용).**

| 질문 | 답 |
|---|---|
| 차례(CD)를 결합하니 Rhysida·PLAY Alternate 에서 늘었나 | **늘었다.** Rhysida 합산 복구율 38.63% → 41.68%(완성된 글자 요소) → 42.92%(조각 포함). PLAY Alternate 22.30% → 25.33%(조각 포함, 요소 기준은 +2자) |
| 지난번 "정답 위치를 알려 준 상한"을 피해 파일 정보만으로 얻었나 | **얻었다.** Rhysida 상한 41,450자 중 41,434자, 조각 16,824자 전부. PLAY Alternate 조각 41,125자 전부. Akira Small 9,752자 전부 |
| 늘지 않은 곳 | Royal, BlackCat(2설정), PLAY Chunk, Akira Large: **0** (읽을 데이터 자체가 없음) |
| 잘못 건진 글자 | 완성된 요소 기준 **0건**. 조각 중 본문이 아닌 다른 XML 의 글자 3,939자(별도 표시), 떠돌이 블록 4자 오류 |
| 차례로 "완전 복구(CRC 확인)"된 엔트리 | **0개.** 차례로 찾은 엔트리는 모두 데이터 일부가 손상돼 부분 복구만 됨 → 이미지·엔트리 완전 복구율은 변화 없음 |
| 재조립 | 100% 가 ZIP·XML 구조 검사를 통과. **한글에서 열리는지는 확인하지 않음** (샘플 10종 제공) |

**주의.** Medusa 만 검증용 피해 파일이 있다. 나머지 패밀리는 팀 패턴이 알려 주는 구간을 0xA5 로 덮은 **무해 재현**이며, Akira·PLAY 는 판별(identify) 미구현이라 손상 구간을 직접 알려 주었다. 숫자를 인용할 때 이 구분을 함께 적어야 한다.

## 1. 실험 구분 (섞지 않음)

| 구분 | 내용 | 해당 |
|---|---|---|
| 실제 피해 파일 | 없음 (실제 랜섬웨어 피해 표본 미보유) | — |
| 합성 시뮬레이션(검증용 피해 파일) | 팀 시뮬레이터가 만든 `sim_medusa_v4` 100개. 팀 판별 모듈이 구간을 **스스로** 알아냄 | Medusa |
| 무해 손상 재현 | 팀 패턴 함수가 준 구간을 0xA5 로 덮음. 구간을 **직접 제공** | 나머지 전부 (+ Medusa 대조: 피해 파일과 결과 동일) |
| 원본 구조를 쓴 참고 상한 | 지난 연구의 상한값만 인용. 이번 복구에는 원본 위치를 주지 않음 | 4장 격차 표 |

새 암호화 기능·공격 기능은 추가하지 않았다. 원본은 읽기 전용으로 열고 채점에만 썼다. 패밀리 설정은 팀 `RUNS` 그대로다.

## 2. 구조 (아키텍처)

```
피해 파일 ─▶ [팀] identify/detector : 손상 구간 판정
          ─▶ [팀] extractor.extract : 로컬 헤더가 산 엔트리 (기존 방식, 결과 그대로 보존)
          ─▶ engine.scan_central_directory : 차례 레코드를 서명으로 탐색 (EOCD 없어도 됨, 손상 구간에 걸린 레코드는 버림)
          ─▶ engine.locate_cd_entries : 헤더 잃은 엔트리 위치 결정 → adjacent(이웃으로 확정) / candidate(후보)
          ─▶ engine.recover_cd_entry : CRC-32 맞으면 Complete(위치 'crc'), 아니면 deflate_resync 로 부분 복구
          ─▶ deflate_resync (공통 모듈, 패밀리 구분 없음) : 블록 안 재동기화, 모르는 바이트 표시
          ─▶ engine.orphan_scan : 주인을 모르는 구간에서 블록 머리 탐색 (전부 Fragment 등급)
          ─▶ 등급: Complete / Partial / Resync / Fragment / Unknown  (+ crc_verified, location)
          ─▶ rebuild.rebuild : Strict(확인된 것만) / Extended(조각을 '복구 도구' 부록으로 분리)
평가(원본 사용은 여기서만) ─▶ evaluate_engine → summarize_engine → plot_engine
```

### 모듈과 변경 기록

| 파일 | 상태 | 내용 |
|---|---|---|
| `modules/common/*`, `m2_detector/detector.py`, `m3_recovery/extractor.py`, `m4_evaluation/evaluate.py`, `patterns/*` | **변경 없음** | 팀 코드 그대로 호출 |
| `modules/m3_recovery/deflate_resync.py` | 기존(지난 연구) | 공통 재동기화. 이번에 수정 없음 |
| `modules/m3_recovery/engine.py` | **신규** | 차례 탐색 + 위치 확정 + 복합 복구. 패밀리별 분기 없음 |
| `modules/m3_recovery/rebuild.py` | **신규** | 재조립. `repair_xml` 은 기존 `rebuild_hwpx.py` 에서 옮김. DOCTYPE/ENTITY 가 든 XML 은 넣지 않음 |
| `modules/m3_recovery/blank_template.hwpx` | 복사 | 기존 `blank.hwpx` |
| `modules/m4_evaluation/evaluate_engine.py`, `summarize_engine.py`, `plot_engine.py`, `baseline_infozip.py`, `make_samples.py` | **신규** | 평가·요약·그래프·기준선·샘플 |
| `tests/test_engine.py` | **신규** | 16개 테스트 |

## 3. 실험군과 결과

| 실험군 | 실제 구현 | 상태 |
|---|---|---|
| Baseline 1 일반 ZIP 도구 | Python `zipfile` (전 패밀리), Info-ZIP `zip -FF` (4개 실행) | 실측 |
| Baseline 2 기존 추출 | 팀 `extractor.extract` | 실측 |
| Baseline 3 기존 재조립 | 기존 `rebuild_hwpx.py` | 지난 연구 실측값 인용 |
| A 기존 재동기화 | `deflate_resync` (헤더 산 엔트리만) | 실측 |
| B 고도화 DEFLATE | A + 떠돌이 블록 탐색 | 실측 |
| C CD + 기존 복구 | 차례로 찾고 앞부분만 해제 | 실측 |
| D CD + 고도화 DEFLATE | 차례 + 재동기화 (완성 요소) | 실측 |
| E D + 부분 XML | D + 문자 조각 (별도 지표) | 실측 |
| F E + 이미지·미리보기 | 차례로 찾은 이미지·PrvText | 실측 (증가 0) |
| G F + 재조립 | `rebuild` strict / extended | 실측 (한글 열람 미확인) |
| H 추가 기술 | 떠돌이 블록 탐색 | 실측 |
| OCR (PrvImage) | — | **미측정**: 한국어 OCR 데이터 없음(PC·작업 환경 모두 eng 만) |
| 언어 모델로 빈칸 추정 | — | **미구현(의도적)**: 내용을 지어내는 방식이라 금지 조건에 해당 |

### 3-1. 본문 복구율 (문서별 평균 %, 전체 100개)

요소 = 완성된 `hp:t` 글자 요소만(기존 지표와 같은 종류). 조각 포함 = 요소 + 순서가 맞는 문자 조각(**새 지표, 따로 읽을 것**).

| 패밀리 | 자료 | B1 zipfile | B2 기존 | D 요소 | E 조각 포함 | 향상 %p (조각) | 상대 증가 | 요소가 늘어난 문서 | 조각까지 늘어난 문서 |
|---|---|---|---|---|---|---|---|---|---|
| Medusa | 검증용 피해 파일 | 0.00 | 72.65 | 72.65 | 76.42 | +3.77 | +5.19% | 0 | 23 |
| Rhysida | 무해 재현 | 36.75 | 36.75 | 37.52 | 37.92 | +1.17 | +3.18% | 3 | 8 |
| Royal | 무해 재현 | 17.45 | 17.45 | 17.45 | 17.45 | 0 | 0 | 0 | 0 |
| BlackCat Auto | 무해 재현 | 3.67 | 3.67 | 3.67 | 3.67 | 0 | 0 | 0 | 0 |
| BlackCat SmartPattern | 무해 재현 | 4.26 | 4.26 | 4.26 | 4.26 | 0 | 0 | 0 | 0 |
| Agenda 설정 1 | 무해 재현 | 0.00 | 1.03 | 1.03 | 1.03 | 0.00 | 0 | 0 | 1 |
| Agenda 설정 2 | 무해 재현 | 1.00 | 1.01 | 1.01 | 1.05 | +0.04 | +3.96% | 0 | 1 |
| Akira Small (59개) | 무해 재현 | 25.97 | 25.97 | 25.97 | 26.45 | +0.48 | +1.85% | 0 | 2 |
| Akira Large (41개) | 무해 재현 | 97.17 | 97.17 | 97.17 | 97.17 | 0 | 0 | 0 | 0 |
| Akira 후속 | 무해 재현 | 78.23 | 87.47 | 87.47 | 89.41 | +1.94 | +2.22% | 0 | 13 |
| PLAY Chunk | 무해 재현 | 0.00 | 0.62 | 0.62 | 0.62 | 0 | 0 | 0 | 0 |
| PLAY Alternate | 무해 재현 | 23.01 | 23.58 | 23.58 | 23.92 | +0.34 | +1.44% | 1 | 3 |

Info-ZIP `zip -FF` (문서 평균): Medusa 피해 파일 66.36%, Rhysida 36.75%, Akira(auto 전체) 55.16%, PLAY Alternate 23.58%. 기존 방식(B2)과 같거나 낮다 — 이 도구는 손상된 엔트리의 앞부분을 건지지 않는다.

**글자를 모두 합쳐 계산(합산 %)** — 큰 문서의 영향이 크다. 발표에는 평균과 합산 중 하나만 골라 일관되게 쓸 것.

| 패밀리 | B2 | D 요소 | E 조각 포함 | 추가 요소 글자 | 추가 조각 글자 |
|---|---|---|---|---|---|
| Medusa (피해 파일) | 80.69 | 80.69 | 83.56 | 0 | 38,841 |
| Rhysida | 38.63 | **41.68** | **42.92** | 41,434 | 16,824 |
| Agenda 설정 1 / 2 | 2.09 / 0.54 | 같음 | 2.15 / 1.33 | 0 | 841 / 10,837 |
| Akira Small | 43.30 | 43.30 | 45.25 | 0 | 9,752 |
| Akira 후속 | 86.15 | 86.15 | 88.77 | 0 | 35,618 |
| PLAY Alternate | 22.30 | 22.30 | 25.33 | 2 | 41,125 |
| Royal, BlackCat, Akira Large, PLAY Chunk | 변화 없음 | | | 0 | 0 |

### 3-2. 크기 그룹 (문서 평균 %)

| 패밀리 | 1MiB 미만: B2 → E 조각 | 1MiB 이상: B2 → E 조각 |
|---|---|---|
| Medusa | 45.30 → 52.84 | 100 → 100 |
| Rhysida | 0 → 0 | 73.50 → 75.84 (요소 75.05) |
| Akira Small | 12.65 → 13.22 | 100 → 100 (9개) |
| Akira 후속 | 77.28 → 81.15 | 97.66 → 97.66 |
| PLAY Alternate | 0 → 0 | 47.16 → 47.84 |
| Agenda 설정 2 | 0 → 0 | 2.02 → 2.11 |

"1MiB 이상이면 효과가 있다"는 말은 패밀리마다 다르다. Medusa·Akira 는 **작은 문서**에서, Rhysida·PLAY Alternate 는 **큰 문서**에서 늘었다. 후자는 작은 문서가 통째로 손상돼 건질 것이 없기 때문이다.

### 3-3. 기술을 하나씩 뺐을 때 (Ablation, 합산 %p, 조각 포함 지표)

| 패밀리 | 차례(CD) 제거 | 재동기화 제거 | 떠돌이 탐색 제거 | 조각 제거 |
|---|---|---|---|---|
| Medusa (피해 파일) | 0 | −2.86 | −0.70 | −2.86 |
| Rhysida | **−4.29** | **−4.29** | 0 | −1.24 |
| Akira Small | −1.96 | −1.96 | 0 | −1.96 |
| Akira 후속 | 0 | −2.62 | 0 | −2.62 |
| PLAY Alternate | **−3.03** | **−3.03** | 0 | −3.03 |
| Agenda 설정 1 / 2 | 0 | −0.06 / −0.80 | −0.06 / −0.80 | 같음 |

읽는 법: Rhysida·PLAY Alternate·Akira Small 은 **차례와 재동기화 둘 다 있어야** 늘어난다(하나만 빼도 전부 사라짐 = 결합 효과). 차례만 쓴 C 는 B2 와 같다. Medusa·Akira 후속은 차례 없이 재동기화만으로 늘어난다.

### 3-4. 엔트리·이미지·미리보기

차례로 위치를 찾은 엔트리: Rhysida 990, Akira Large 738, Akira 후속 589, BlackCat Auto 500, PLAY Alternate 497, BlackCat Smart 480, Royal 475, Akira Small 382, Medusa 93, Agenda 70 / 38, PLAY Chunk 0. 이 중 위치가 후보로 남은 것 1개(PLAY Alternate), **CRC 로 완전 복구된 것 0개**. 그래서 엔트리 완전 복구율과 이미지 완전 복구율은 기존과 같다(예: Rhysida 이미지 35.55%, Akira 후속 75.50%, Medusa 88.81%). 미리보기 텍스트 확보율도 같다. 본문은 못 건지고 미리보기만 남은 문서: Medusa 9, Akira Small 8, Rhysida 6, PLAY Alternate 2, Akira 후속 2.

### 3-5. 처리 비용 (문서 1개, ms, 4개 동시 실행 상태에서 측정)

| 패밀리 | 기존 평균 | 엔진 평균 | 중앙값 | 최대 |
|---|---|---|---|---|
| Medusa | 92.7 | 267.8 | 129.1 | 2,899 |
| Rhysida | 31.8 | 207.1 | 2.1 | 14,461 |
| Agenda 설정 1 | 1.5 | 361.2 | 1.0 | 8,871 |
| Akira 후속 | 73.6 | 88.6 | 29.3 | 715 |
| PLAY Chunk | 14.1 | 157.7 | 0.9 | 6,841 |
| PLAY Alternate | 31.2 | 354.4 | 3.2 | 6,598 |

재조립은 문서당 평균 0.12~1.05초. 작업 프로세스 최대 메모리 약 486MB(여러 문서를 처리한 프로세스 기준). 순수 Python 이라 느리다. 최대 14초 문서가 있다.

## 4. 실패 원인 재분석과 격차

본문 section 153개(Akira Small 88, Large 65)를 손상 모양으로 나눈 뒤 네 가지로 묶었다.

| 패밀리 | 정상(A) | ① 현재 알고리즘으로 개선(F·G) | ② 새 기술(차례)로 개선 | ③ 우회(미리보기만 남은 문서) | ④ 데이터 없음(B·D·차례 없는 C) |
|---|---|---|---|---|---|
| Medusa | 110 | 25 | 0 | 9 | 11 |
| Rhysida | 60 | 0 | 8 | 6 | 85 |
| Royal | 28 | 0 | 1 (얻은 글자 0) | 0 | 124 |
| BlackCat Auto / Smart | 13 / 14 | 0 | 0 | 0 | 140 / 138 |
| Agenda 설정 1 / 2 | 1 / 2 | 0 | 0 | 0 | 150 / 151 |
| Akira Small | 35 | 0 | 2 | 8 | 51 |
| Akira Large | 62 | 0 | 0 | 0 | 3 |
| Akira 후속 | 124 | 16 | 0 | 2 | 9 |
| PLAY Chunk | 9 | 0 | 0 | 0 | 144 |
| PLAY Alternate | 39 | 0 | 3 | 2 | 111 |

(E "뒤만 손상"은 앞부분이 이미 기존 방식으로 건져지므로 표에서 뺐다. 전체 수치는 `engine_failure_causes.csv`.)

**네 단계 격차 (추가로 얻은 글자 수)**

| 패밀리 | ① 후보로 본 section | ② 지난 상한(원본 위치 제공) | ③ 실제 복구 (피해 파일 정보만) | ④ 최종 재조립본(Extended)에 실림 |
|---|---|---|---|---|
| Rhysida | 8 | 요소 41,450 + 조각 16,824 | 요소 41,434 + 조각 16,824 | 58,287 |
| PLAY Alternate | 3 | 요소 93 + 조각 41,125 | 요소 2 + 조각 41,125 | 41,231 |
| Akira Small | 2 | 조각 9,752 | 조각 9,752 | 12,890 (미리보기에서 온 글자 포함) |
| Agenda 설정 1 / 2 | 떠돌이 블록 | 841 / 10,837 | 841 / 10,837 | 841 / 10,837 |
| Medusa | 25 | 미측정 | 조각 38,841 | 45,410 |
| Akira 후속 | 16 | 미측정 | 조각 35,618 | 37,326 |

②와 ③의 차이는 Rhysida 16자, PLAY Alternate 91자뿐이다. 즉 **남은 손실은 "위치를 몰라서"가 아니라 "데이터가 덮여서"** 다. Strict 재조립본에는 조각을 싣지 않으므로 ④는 Extended 기준이다.

## 5. 재조립 평가 (자동 구조 검사, 한글 열람 미확인)

| 패밀리 | ZIP·XML 통과 | 피해 문서 본문으로 재조립 | 미리보기만 실음 | 본문 글자(Strict, 평균 %) | 원본에 없는 글자 | 이미지 유지율 | header.xml 을 피해 문서에서 얻음 | 끊긴 이미지 참조가 있는 문서 |
|---|---|---|---|---|---|---|---|---|
| Medusa | 100% | 86 | 9 | 71.46 | 0 | 88.81% | 5% | 42 |
| Rhysida | 100% | 39 | 6 | 36.75 | 0 | 35.55% | 0% | 39 |
| Royal | 100% | 19 | 0 | 17.45 | 0 | 23.65% | 1% | 19 |
| BlackCat Auto / Smart | 100% | 4 / 5 | 0 | 3.67 / 4.26 | 0 | 2.83 / 3.05% | 0% | 4 / 5 |
| Agenda 1 / 2 | 100% | 2 / 2 | 0 | 0.98 / 1.01 | 0 | 0.92 / 1.70% | 0% | 2 / 2 |
| Akira Small | 100% | 17 (59 중) | 8 | 25.97 | 0 | 53.11% | 1.69% | 14 |
| Akira Large | 100% | 41 (41 중) | 0 | 97.17 | 0 | 45.43% | 2.44% | 41 |
| Akira 후속 | 100% | 97 | 2 | 86.80 | 0 | 75.50% | 5% | 54 |
| PLAY Chunk | 100% | 1 | 0 | 0.62 | 0 | 33.99% | 1% | 0 |
| PLAY Alternate | 100% | 29 | 2 | 23.58 | 0 | 40.23% | 0% | 28 |

- 기존 재조립(Baseline 3)의 "쓸 수 있는 문서" 수: Medusa 86, Akira 후속 96, Akira Large 41, Rhysida 39, PLAY Alternate 29, Royal 19, Akira Small 17, BlackCat 3~4, Agenda 2, PLAY Chunk 1. 새 재조립은 본문 문서 수가 거의 같고(Akira 후속 +1), 미리보기만 남은 문서를 추가로 살린다.
- **가장 큰 약점: 서식(header.xml).** 대부분의 패밀리가 파일 앞부분을 손상시켜 header.xml 을 0~5% 문서에서만 얻는다. 나머지는 빈 틀의 서식을 쓰므로 **글자 모양·문단 모양은 복구되지 않는다.** 틀에서 온 엔트리는 보고서에 `template` 로 표시하고 복구량에 넣지 않았다(문서당 평균 3~9개).
- Extended 본의 부록 글자 중 원본 본문에서 확인된 비율: Rhysida 58,287 / 67,358, PLAY Alternate 41,231 / 44,151, Akira 후속 37,326 / 41,463. 나머지는 다른 XML(머리말 등)의 글자나 위치가 어긋난 조각이며, 원본 어디에도 없는 글자는 0자였다.
- 문단 순서: 본문은 앞부분만 그대로 싣기 때문에 순서가 유지된다(BlackCat Smart 1개 문서만 일부 불일치).

### 한글에서 직접 열어 볼 샘플

`ransomwhere_engine_results/samples/` 에 10개 사례 폴더(원본·손상본·기존 추출·개선 추출·Strict·Extended·보고서)와 `열람_체크리스트.csv` 가 있다. "손상 표시" 사례는 02 번에 합쳤다. **열림 여부 칸은 비어 있다. 직접 열어 보고 적어야 한다.** 도구가 넣은 안내 문단은 줄 배치 정보(linesegarray)가 없어 한글이 다시 계산해야 하므로, 이 부분이 열람 실패 원인이 될 수 있다.

## 6. 다른 복구 기술 조사

| 기술 | 출처 | 내용 | 우리와의 관계 |
|---|---|---|---|
| White Phoenix | CyberArk, https://github.com/cyberark/White-Phoenix · https://www.cyberark.com/resources/threat-research-blog/white-phoenix-beating-intermittent-encryption | 간헐 암호화 파일에서 ZIP 로컬 헤더(`PK\x03\x04`)를 찾아 살아남은 엔트리를 꺼냄. pdf·docx·xlsx·pptx·zip 등 지원, HWPX 는 대상 아님 | **선행 기술.** 우리 Baseline 2 와 같은 종류. 헤더를 잃은 엔트리와 손상 뒤쪽은 다루지 않음 |
| 손상된 DEFLATE 재구성 | R. Brown, DFRWS 2011, https://dfrws.org/sites/default/files/session-files/2011_USA_paper-reconstructing_corrupt_deflated_files.pdf (후속 2013) | 손상 뒤 동기 지점을 찾고 모르는 바이트를 표시한 뒤 언어 모델로 추정 | **선행 기술.** 재동기화와 '모름' 표시는 이 연구가 먼저다. 우리는 추정 단계를 **쓰지 않는다** |
| rapidgzip 블록 탐색 | arXiv 2308.08955, https://arxiv.org/abs/2308.08955 | 동적 블록 머리를 빠르게 찾는 방법과 오탐률 | **선행 기술.** 블록 머리 3단계 검사에 참고 |
| Info-ZIP `zip -F/-FF` | Info-ZIP zip 설명서 | 차례가 없으면 로컬 헤더로 다시 만듦 | **직접 측정(Baseline 1).** 기존 방식보다 낮거나 같음 |
| zipdetails `--scan` | Perl 배포 도구 | 서명으로 ZIP 구조를 훑어봄 | 분석 보조. 복구 기능 아님 |
| 차례로 로컬 헤더 대체 | ZIP 규격(APPNOTE)의 중복 정보 | 차례에 이름·크기·CRC·위치가 다시 적혀 있음 | 규격에 있는 성질. **신규 아님** |
| OOXML 손상 문서 추출, Medusa 복구 논문 | 프로젝트 자료(PDF 2편) | 손상 OOXML 에서 데이터 추출 / Medusa 피해 파일 복구 | 배경 자료 |
| 7-Zip 등 다른 압축 도구의 손상 처리 | — | — | **미조사** (출처를 확인하지 못해 적지 않음) |

**우리 것이라고 말할 수 있는 범위**: (1) 위 기술들을 HWPX 와 팀의 손상 구간 지도에 **적용·결합**한 것, (2) 차례의 크기 정보로 끝 지점을 맞추고 이웃 엔트리로 위치를 확정/후보로 나누는 절차, (3) 등급·CRC·위치 확정 여부를 끝까지 들고 가서 재조립에서 구분해 싣는 것, (4) 12개 설정 동일 조건 비교. 재동기화나 차례 활용 자체를 새 기술이라고 하면 안 된다.

## 7. 안전성

| 위험 | 대응 | 테스트 |
|---|---|---|
| 압축 폭탄·과도한 메모리 | 엔트리 256MB, 문서 합계 1GB 상한. 차례의 크기 필드가 상한을 넘으면 레코드 거부. 떠돌이 탐색 2MB 예산 | `test_bad_fields_are_rejected` |
| 비정상 경로 | `..`, 절대 경로, `\`, `:`, 제어 문자 거부 | `test_safe_name` |
| 손상된 크기 필드·잘못된 경계 | 손상 구간에 걸린 차례 레코드는 믿지 않음. 엔트리는 차례보다 앞에 있어야 함 | `test_record_in_damage_is_dropped` |
| 잘못된 위치 | 확정 못 하면 `candidate`, 요소로 올리지 않고 조각 등급으로만 | `test_wrong_location_stays_candidate` |
| XML 외부 엔티티 | DOCTYPE/ENTITY 가 든 XML 은 재조립에 넣지 않음 | `test_doctype_xml_is_not_copied` |
| 비정상 이미지 | CRC 확인된 이미지만 넣음. 평가의 이미지 열기 검사는 PIL `verify` | — |
| 복구 안 된 내용을 정상처럼 표시 | 등급·출처(`recovered/repaired/template/generated`) 기록, 안내 문단에 `[복구 도구]` 표시, `hancom_open_checked: false` | `test_partial_body_marks_damage` 등 |

테스트: 통합본 기준 157개 실행, 148 통과, 9 건너뜀(팀 기존 skip), 실패 0. 로그 `results/evaluation/engine/test_log.txt`.

## 8. 열두 가지 질문에 대한 답

1. **기존 DEFLATE 방식의 가장 큰 한계** — 로컬 헤더가 살아 있고 중간만 뚫린 본문(F·G)에만 쓸 수 있었다. 그런 본문은 Medusa 25개, Akira 후속 16개뿐이었다.
2. **그 한계를 실제로 푼 기술** — 차례(CD)로 헤더 잃은 본문의 위치·크기를 얻어 재동기화에 넘긴 것. Rhysida 8개, PLAY Alternate 3개, Akira Small 2개 본문이 새로 대상이 됐다.
3. **Rhysida·PLAY 에서 늘었나** — 늘었다. Rhysida 합산 +3.05%p(요소) / +4.29%p(조각 포함), PLAY Alternate +3.03%p(조각 포함; 요소는 사실상 0). PLAY Chunk 는 차례가 전부 손상돼 0.
4. **상한 데이터를 피해 구조 정보만으로 확보했나** — 그렇다. 4장 표 참고(차이 16자, 91자).
5. **DEFLATE + 재조립이 단독보다 효과적인가** — 건진 글자 수는 같다(재조립은 글자를 늘리지 않음). 효과는 "문서 형태로 전달"이다. 다만 조각은 Extended 부록에만 실리고, 한글 열람은 미확인이라 **효과가 있다고 아직 말할 수 없다.**
6. **다른 기술 중 가장 효과가 큰 것** — 차례 결합. 떠돌이 블록 탐색은 Medusa +0.70%p, Agenda +0.06/+0.80%p 로 작고 느리다. `zip -FF` 는 기존보다 못하다. OCR 은 미측정.
7. **실제로 높인 패밀리** — Rhysida(요소 기준으로도), 조각 포함 기준으로 Medusa·Akira 후속·PLAY Alternate·Akira Small, 아주 조금 Agenda.
8. **구조적으로 어려운 패밀리** — Royal, BlackCat, PLAY Chunk, Agenda, 그리고 1MiB 미만의 Rhysida·PLAY Alternate. 본문이 통째로 덮였거나 허프만 표가 있는 블록 시작이 없어 읽을 데이터가 없다.
9. **개발 비용 대비 향상** — 차례 결합: 약 140줄(engine.py 전체 377줄), 2~3개 패밀리에서 +2~4%p(합산) → 가장 좋음. 재동기화: 이미 있음. 떠돌이 탐색: 약 50줄이지만 최대 수 초 추가, 이득 미미 → 기본 꺼짐 권장. 재조립: 사용자에게 가장 눈에 보이지만 한글 열람 검증이 남음.
10. **핵심 기술 선정** — "손상 구간 지도 + 차례 결합 + 재동기화 + 등급 표시"를 하나의 **복합 복구 엔진**으로 내세우고, 재조립은 "확인된 것만 싣는 Strict"를 기본으로 한다.
11. **공개 도구와의 차별점** — White Phoenix·`zip -FF` 는 헤더가 산 엔트리만 꺼낸다. 우리는 (a) 헤더를 잃은 엔트리를 차례로 찾고 (b) 손상 뒤쪽 글자를 건지며 (c) 무엇이 확인됐고 무엇이 아닌지 표시하고 (d) HWPX 로 다시 묶는다. 단, 각 부품은 선행 기술이다.
12. **남은 기간에 먼저 할 것** — ① 샘플 10종을 한글에서 열어 체크리스트 채우기(열리지 않으면 안내 문단 방식 수정) ② Akira·PLAY 판별(identify) 구현: 지금은 구간을 직접 준다 ③ 실제 피해 표본 확보 또는 한계 명시 ④ 엔진 속도(순수 Python).

## 9. 한계

- 실제 랜섬웨어 피해 파일이 아니다. Medusa 는 팀 시뮬레이터 산출물, 나머지는 무해 재현이다.
- Akira·PLAY 는 손상 구간을 직접 제공했다. 판별이 틀리면 결과가 달라진다.
- 조각 포함 지표는 새 지표다. 기존 팀 지표(앞부분 일치)와 더하거나 섞어 쓰면 안 된다.
- 조각 중 3,939자(Akira 후속 3,595자 등)는 본문이 아닌 다른 XML 의 글자다. 떠돌이 블록에서 4자 오류가 있었다.
- 한글 열람 미확인. 서식(header.xml)은 대부분 복구되지 않는다.
- OCR 미측정, 7-Zip 등 미조사, 언어 모델 추정 미구현(의도적).
- 처리 시간은 4개 동시 실행 상태의 값이다.

## 10. 실행 방법 (Ubuntu 터미널, 프로젝트 루트에서)

```bash
python3 tests/test_engine.py                                   # 엔진·재조립 테스트 16개
python3 modules/m3_recovery/engine.py <피해파일.hwpx>          # 문서 1개 복구 요약
python3 modules/m4_evaluation/evaluate_engine.py --originals dataset/originals --jobs 4
python3 modules/m4_evaluation/evaluate_engine.py --originals dataset/originals --victims dataset/sim_medusa_v4
python3 modules/m4_evaluation/baseline_infozip.py --originals dataset/originals --run rhysida,play_alternate
python3 modules/m4_evaluation/summarize_engine.py              # engine_*.csv
python3 modules/m4_evaluation/plot_engine.py                   # charts/*.png
python3 modules/m4_evaluation/make_samples.py --originals dataset/originals --victims dataset/sim_medusa_v4 --out samples
```

VS Code 에서 먼저 열어 볼 파일: `modules/m3_recovery/engine.py` (`recover` 함수), `modules/m3_recovery/rebuild.py` (`rebuild` 함수).

결과 파일: `docs_<실행>.csv`(문서별), `engine_family.csv`, `engine_size_groups.csv`, `engine_contribution.csv`, `engine_rebuild.csv`, `engine_failure_causes.csv`, `infozip.csv`, `charts/`, `test_log.txt`.
