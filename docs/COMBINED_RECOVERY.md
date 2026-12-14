# 목차 탐색 + DEFLATE 부분 복구 + 문서 재조립 — 현재 main 에 얹은 내용

기준: 2026-12-11 에 받은 `RansomWhere-main` (패밀리 11개 판별, 목차 읽기 포함) 위에 추가.

## 1. 한눈에

**쉬운 설명.** 팀 main 은 이미 이름표(로컬 헤더)와 목록표(목차)로 서랍을 찾아 "먹물 앞쪽"까지 꺼낸다. 여기에 두 가지를 얹었다. ① 먹물 **뒤쪽**에 남은 글도 다시 읽는다(DEFLATE 부분 복구). ② 건진 것을 새 HWPX 로 다시 묶는다(재조립).

```
피해 문서
 → [팀] identify            패밀리 판별, 암호화 구간
 → [팀] detector.judge      로컬 헤더 엔트리(entries) + 목차로만 찾은 엔트리(headerless)
 → [팀] extractor.extract   정상은 전체, 부분손상은 앞부분            ← 여기까지가 기존 main (변경 없음)
 → [추가] engine.recover    위 결과를 그대로 받고, 손상 구간 뒤쪽을 재동기화로 더 읽음
                            목차 끝 표시(EOCD)가 깨져 팀 모듈이 목차를 못 쓰는 문서는 목차 레코드를 서명으로 찾아 보완
                            구간을 모르는 문서(미상, Agenda 2026)는 엔트리 내부 탐색으로 구간을 스스로 계산
 → [추가] rebuild.rebuild   Strict(확인된 것만) / Extended(조각을 '[복구 도구]' 부록으로) 새 HWPX
```

## 2. 파일

| 파일 | 구분 | 내용 |
|---|---|---|
| `modules/common/*`, `modules/m2_detector/detector.py`, `modules/m3_recovery/extractor.py`, `modules/patterns/*`, `modules/m1_simulator/*`, `modules/m4_evaluation/{evaluate,ceiling,cd_gain,no_text}.py`, 기존 테스트 | **변경 없음** | 그대로 호출만 한다 |
| `app.py` | **수정(추가만)** | `--rebuild` 옵션. 주지 않으면 이전과 완전히 같다. `summary.csv` 열도 그대로 |
| `run_all.py` | **수정(추가만)** | 복합 복구 평가 단계와 `report.html` 의 "1-3. 복합 복구" 표, 새 테스트 3개. `--no-engine` 을 주면 이전과 같다 |
| `modules/m3_recovery/deflate_resync.py` | 추가 | DEFLATE 블록 안 재동기화 (공통 모듈, 패밀리 구분 없음) |
| `modules/m3_recovery/engine.py` | 추가 | 복합 복구. 등급 Complete / Partial / Resync / Fragment / Unknown |
| `modules/m3_recovery/damage_probe.py` | 추가 | 손상 구간 자체 계산 (identify 가 구간을 못 줄 때만 사용) |
| `modules/m3_recovery/rebuild.py`, `blank_template.hwpx` | 추가 | 재조립 |
| `modules/m3_recovery/recover_document.py` | 추가 | 문서 1개: 복구 + 재조립을 한 번에 |
| `modules/m4_evaluation/evaluate_family_deflate.py` | 추가 | 채점 도우미. 실행 목록은 `simulator.RUNS` 를 그대로 읽는다 |
| `modules/m4_evaluation/evaluate_engine.py`, `summarize_engine.py`, `plot_engine.py`, `make_samples.py`, `baseline_infozip.py` | 추가 | 실험군 비교, 요약, 그래프, 한글 열람용 샘플, `zip -FF` 기준선 |
| `modules/m4_evaluation/evaluate_probe.py` | 추가 | 구간을 아는 경우 / 스스로 계산 / 모르는 경우 비교 |
| `modules/m4_evaluation/evaluate_flow.py` | 추가 | 조각 길이 분포, 부록 줄바꿈 추정의 정확도 |
| `tests/test_deflate_family.py`, `test_engine.py`, `test_probe.py` | 추가 | 38개 |

### 팀 코드와 겹치지 않게 한 점

- 목차 읽기는 팀의 `read_directory` / `judge_headerless` 결과를 먼저 쓴다. `engine` 의 서명 탐색(`scan_central_directory`)은 팀 모듈이 목차를 버리는 경우(EOCD 손상, 목차 일부 손상)와, 팀 모듈이 앞부분만 꺼낸 엔트리의 **뒤쪽**을 읽을 때만 쓰인다.
- 팀 모듈이 이미 꺼낸 엔트리는 그대로 두고 재동기화 결과만 덧붙인다. `result["base"]` 는 `extract()` 결과 그대로다.
- 패밀리별 분기를 만들지 않았다. 새 패밀리(HYFLOCK, LockBit, DarkSide, BlackMatter)도 identify 가 구간을 주면 같은 경로로 처리된다.

## 3. 실행 (프로젝트 루트에서)

```bash
python3 app.py --rebuild                         # input 폴더 전체: 기존 결과 + output/<이름>/rebuild/
python3 modules/m3_recovery/recover_document.py <피해문서.hwpx> --out recovered     # 문서 1개만
python3 tests/test_engine.py && python3 tests/test_probe.py && python3 tests/test_deflate_family.py
```

Windows PowerShell 에서는 `python3` 대신 `python` 을 쓴다.

측정 (원본 100개와 팀 시뮬레이터가 만든 `dataset/sim_<실행 이름>` 이 있을 때):

```bash
# 팀이 만든 피해 문서로: 판별(identify)까지 도구가 스스로 한 결과
python3 modules/m4_evaluation/evaluate_engine.py --originals dataset/originals --victims dataset/sim_rhysida --jobs 4
python3 modules/m4_evaluation/evaluate_engine.py --originals dataset/originals --victims dataset/sim_play_alternate --jobs 4
#   (sim_medusa_v4, sim_royal, sim_blackcat, sim_agenda_*, sim_akira, sim_play_firstlast, sim_hyflock, sim_darkside, sim_blackmatter, sim_lockbit2 도 같은 방식)
python3 modules/m4_evaluation/summarize_engine.py
python3 modules/m4_evaluation/plot_engine.py

# 구간 자체 계산 평가
python3 modules/m4_evaluation/evaluate_probe.py --originals dataset/originals --victims dataset/sim_rhysida
python3 modules/m4_evaluation/evaluate_probe.py --originals dataset/originals --jobs 4      # 무해 재현(난수 바이트)
```

결과: `results/evaluation/engine/`, `results/evaluation/probe/`.
VS Code 에서 먼저 볼 파일: `modules/m3_recovery/engine.py` 의 `recover`, `modules/m3_recovery/rebuild.py` 의 `rebuild`.

## 4. 확인한 것과 못 한 것

| 항목 | 상태 |
|---|---|
| 전체 테스트 | 161개 실행, 151 통과, 10 건너뜀(팀 기존 skip), 실패 0 |
| 팀 identify 가 인식하는 푸터(HYFLOCK 형식)를 붙인 합성 문서로 판별 → 복구 → 재조립 | 동작 확인 (암호화는 쓰지 않고 앞 4,096 B 를 난수로 덮음) |
| `app.py --rebuild` | 동작 확인 (옵션 없이는 이전과 같음) |
| **현재 main 기준 패밀리별 복구율** | **미측정** — 작업 환경에 원본 100개와 `sim_*` 폴더가 없다 |
| 새 패턴(play_firstlast, hyflock, darkside, blackmatter, lockbit2) 결과 | **미측정** |
| 한글(한컴오피스) 열람 | **미확인** |

`ENGINE_RESEARCH_REPORT.md` 의 수치(Rhysida 38.63 → 42.92% 등)는 **이전 통합본**(목차를 팀 모듈이 읽기 전, Akira·PLAY 설정이 지금과 다름)에서 잰 것이다. 지금 main 은 목차로 앞부분을 이미 건지므로 기준선(B2)이 달라진다. **발표·보고에는 위 명령으로 다시 잰 값을 써야 한다.**

## 5. 알아 둘 점

- `Complete` 는 CRC-32 가 맞은 것뿐이다. 재동기화로 얻은 글자는 `Resync`(완성된 글자 요소) 와 `Fragment`(문자 조각)로 따로 둔다. 기존 팀 지표(앞부분 일치)와 섞어 더하면 안 된다.
- Strict 재조립본에는 확인된 엔트리와 앞부분만 싣는다. 조각은 Extended 본의 부록에만 실린다.
- 틀(`blank_template.hwpx`)에서 가져온 엔트리는 보고서에 `template` 로 표시하고 복구량에 넣지 않는다. header.xml 을 잃으면 글자·문단 서식은 복구되지 않는다.
- 재동기화와 목차 활용은 선행 기술(Brown, DFRWS 2011 / ZIP 규격)의 적용이다.
- 순수 Python 이라 큰 본문에서는 문서당 수 초가 걸릴 수 있다.

## 6. 12월 13~14일 변경

- **부록 표시.** Extended 재조립본의 부록을 "읽힌 순서대로 이은 글"로 싣는다(`engine.flow_structure`, `flow_paragraphs`). 읽지 못한 자리는 `□` 로 남기고 내용을 채우지 않는다. 줄바꿈만 추정이다(조각 사이 120 B 이상 또는 문단 태그 흔적, 원본 문단과 95.6% 일치).
- **떠돌이 블록 탐색은 기본 꺼짐.** `engine.recover(..., use_orphan=True)` 로만 켠다. 평가 스크립트는 따로 재기 위해 켜서 돌리고, 최종 수치(E)에는 넣지 않는다(선택 기능을 켠 값은 H).
- **재조립본의 저장 방식.** 피해 문서에서 온 엔트리는 원래의 방식(무압축 / DEFLATE)을 따른다.
- **한글 2022 열람.** 재조립본 3개(H095 Extended·Strict, H033 Strict)를 직접 열어 확인했다. 4장의 "한글 열람 미확인"은 이 3개를 뺀 나머지에 해당한다.
- 최신 수치와 한계는 `FINAL_REPORT.md` 에 있다. 이 문서 4장의 "미측정" 가운데 "현재 main 기준 패밀리별 복구율"과 새 패턴 결과는 `sim_*` 피해 문서로 측정을 마쳤다(12월 14일, `python run_all.py`, 13개 설정 1,300개 문서, 오류 0).
- 4장 아래의 "Rhysida 38.63 → 42.92%" 는 이번 `sim_*` 실측(글자 합산, 조각 포함)에서도 같은 값이 나왔다. 그 밖의 `ENGINE_RESEARCH_REPORT.md` 수치는 다시 대조하지 않았다.
