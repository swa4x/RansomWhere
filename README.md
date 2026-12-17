# HWPX-Recovery

간헐 암호화 랜섬웨어로 손상된 HWPX 문서에서, 키 없이 남아 있는 본문과 이미지를 꺼내는 PoC.

피해 문서를 넣으면 ① 어떤 랜섬웨어에 당했는지 판별하고 ② 그 패밀리의 암호화 구간에 맞춰 남은 내용을 꺼낸 뒤 ③ 결과 리포트를 낸다.
`--rebuild` 를 주면 ④ 암호화 구간 뒤쪽에 남은 글까지 읽고 ⑤ 건진 내용을 새 HWPX 로 다시 묶는다 (아래 "복합 복구와 재조립").
지금 판별하는 패밀리는 Medusa, Royal, Rhysida, BlackCat, Agenda, Akira, Play, HYFLOCK, LockBit(2.0), DarkSide, BlackMatter 열한 개다.

| 패밀리 | 푸터로 식별 | 암호화 구간을 정하는 방법 | 판별 |
|---|---|---|---|
| Medusa | 끝 344 B, `MEDUSA` 시그니처 | 푸터의 간격 | 확정 |
| Royal | 끝 528 B, 크기 8 B + -ep 8 B | 푸터의 -ep 값 | 확정 |
| Rhysida | 끝 1036 B, 길이 칸 두 개 + 버전 칸 | 크기만으로 정해짐 | 확정 |
| BlackCat | 끝 268 B, 앞뒤 같은 표식 4 B | 모드 후보 중 파일에 남은 증거와 맞는 것 | 패밀리 확정, 모드 추정 |
| Akira | 끝 534 B, 0 열두 개 + 모드 + 비율 + 원본 크기 | 푸터의 모드와 비율 | 확정 |
| Play | 끝 1064 B, 청크 크기 칸 + 표식의 xxHash32 | 규칙 후보 두 개 중 증거와 맞는 것 | 패밀리 확정, 규칙 추정 |
| HYFLOCK | 끝 556 B, 표식 `HFLKEY01` | 푸터의 암호화 길이 (앞 4,096 B) | 확정 |
| LockBit 2.0 | 끝 512 B, 표시 없음 | 앞 4 KB | 추정 (Agenda 2022 와 증거로 구분) |
| DarkSide | 끝 144 B, 표시 없음 | 앞 0x80000 B (FAST) | 추정 |
| BlackMatter | 끝 132 B, 표시 없음 | 앞 1 MiB | 추정 |
| Agenda 2022 | 끝 512 B, 표시 없음 | 설정 후보 중 증거와 맞는 것 | 추정 (증거가 없으면 미상) |
| Agenda 2026 | 끝 30 B 문자열 | 규칙 미확인 | 판별만 |

구간을 정하지 못한 문서(미상, Agenda 2026)는 CRC-32 가 맞는 엔트리만 건진다.
후보를 증거로 가르지 못하면 후보들의 암호화 구간을 합쳐서 쓴다 (덜 암호화된 쪽을 잘못 고르지 않도록).
표시가 없는 푸터(512, 144, 132 B)는 '원본 끝에서 ZIP 목차가 정확히 끝나는가'로 길이를 가린다. 앞부분만 암호화하는 패밀리는
파일 끝이 평문이라 이 방법이 통하고, 전체가 암호화된 작은 파일은 가릴 수 없어 '미상'이 된다.

## 폴더 구조

```
HWPX-Recovery/
├── app.py                      통합 진입점: input → 판별 → 판정 → 추출 → output + 리포트 (--rebuild: 복합 복구 + 재조립)
├── run_all.py                  전체 실험을 한 번에 돌리고 results/report.html 을 만든다
├── modules/
│   ├── common/
│   │   ├── hwpx_core.py        간격표, 암호화 구간, 로컬 헤더 찾기, 부분 압축 해제
│   │   ├── footer.py           Medusa 푸터 읽기, 변종 간격 추정
│   │   └── identify.py         패밀리 판별: 푸터 모양 → 패밀리, 패턴 후보 → 암호화 구간
│   ├── m1_simulator/
│   │   ├── simulator.py        원본 → 패밀리별 피해 문서 + 라벨 (RUNS 목록)
│   │   └── dataset_report.py   원본 점검, 구조 통계
│   ├── m2_detector/
│   │   └── detector.py         엔트리 식별, 4상태 판정, CRC-32 확인
│   ├── m3_recovery/
│   │   ├── extractor.py        본문 텍스트·이미지 추출 (정상은 전체, 부분손상은 앞부분)
│   │   ├── engine.py           복합 복구: extractor 결과 + 목차 보조 탐색 + 암호화 구간 뒤쪽 읽기, 신뢰 등급
│   │   ├── deflate_resync.py   DEFLATE 부분 복구 (압축 스트림 중간부터 다시 읽기, 패밀리 구분 없음)
│   │   ├── damage_probe.py     손상 구간 자체 계산 (판별이 구간을 못 줄 때만)
│   │   ├── rebuild.py          건진 내용을 새 HWPX 로 재조립 (strict / extended)
│   │   ├── recover_document.py 문서 1개: 복합 복구 + 재조립을 한 번에
│   │   └── blank_template.hwpx 재조립에 쓰는 빈 틀
│   ├── patterns/               패밀리별 암호화 구간 함수 (docs/pattern_spec.md)
│   └── m4_evaluation/
│       ├── ceiling.py          복구 상한 (원본만으로 예측)
│       ├── evaluate.py         복원율 채점, 방식 비교
│       ├── no_text.py          본문을 못 얻은 문서의 원인
│       ├── cd_gain.py          목차만으로 얻는 이득 예측
│       ├── evaluate_engine.py  복합 복구 실험군 비교 (evaluate_family_deflate.py 의 채점 함수를 쓴다)
│       ├── summarize_engine.py, plot_engine.py    복합 복구 결과 요약 표, 그래프
│       ├── evaluate_probe.py   손상 구간 자체 계산 평가
│       ├── evaluate_flow.py    조각 길이 분포, 부록 줄바꿈 추정의 정확도
│       └── make_samples.py, baseline_infozip.py   한글 열람용 샘플과 체크리스트, zip -FF 기준선 (zip 프로그램이 있을 때만)
├── tests/                      test_detector.py, test_footer.py, test_extractor.py, test_patterns.py, test_identify.py,
│                               test_engine.py, test_probe.py, test_deflate_family.py
├── input/                      분석할 피해 문서를 넣는 곳
├── output/                     복구 결과가 나오는 곳
├── dataset/                    originals(원본), sim_<실행 이름>(피해 문서 + labels): sim_medusa_v4, sim_royal, sim_rhysida, sim_blackcat, sim_agenda_*
├── results/                    측정 결과 (csv). 복합 복구 결과는 results/evaluation/engine/
├── servers/
│       └── app.py
└── docs/                       structure_analysis.md, dataset_report.md, pattern_spec.md,
                                COMBINED_RECOVERY.md(복합 복구 구조), FINAL_REPORT.md(복합 복구 결과와 한계), index.html
```

`common` 은 m2 ~ m4 가 함께 쓴다. `m1_simulator` 는 일부러 `common` 을 쓰지 않는다.
만드는 쪽과 판정하는 쪽이 같은 코드를 쓰면 규칙이 틀려도 테스트로 드러나지 않기 때문이다.
Medusa 는 구간 규칙까지 양쪽이 따로 구현한다. 다른 패밀리는 구간 계산을 `patterns` 에서 함께 쓰고
(손계산 예시로 검증: `tests/test_patterns.py`), 푸터만 만드는 코드(m1)와 읽는 코드(`identify.py`)를 따로 짰다.
복구 쪽(m2, m3, app.py)은 원본·라벨·키를 읽지 않는다. 그것들은 m1 과 m4, tests 만 본다.

## 설치 (Windows)

```powershell
py -m venv .venv-win
.venv-win\Scripts\activate
pip install -r requirements.txt
```

파이썬 3.9 이상. `cryptography` 는 시뮬레이터만 쓴다.

## 도구로 쓰기

`input` 폴더에 피해 문서를 넣고 실행한다.

```powershell
python app.py
```

문서마다 `output\<이름>\` 에 `report.txt`(판별 결과, 판정표, 추출 결과), `_text.txt`(본문), `_preview.txt`(미리보기 텍스트),
건진 엔트리 파일이 나온다. 앞부분만 건진 엔트리는 이름 끝에 `.partial` 이 붙는다. 전체 요약은 `output\summary.csv`.
전체가 암호화된 문서(예: BlackCat Auto 의 10MB 이하)는 리포트에 "전체 암호화 (복구 대상 아님)"으로 나온다.

파일 하나의 판별 결과만 볼 때:

```powershell
python modules\common\identify.py <피해 문서>
```

## 실험 순서

한 번에 돌릴 때 (피해 문서 만들기 → 판별·복구·채점 → 복합 복구 평가 → 테스트 → `results\report.html`):

```powershell
python run_all.py                          # 전체
python run_all.py --runs medusa_v4,royal   # 일부 패밀리만
python run_all.py --no-engine              # 복합 복구 평가 생략 (빠름)
```

복합 복구 평가는 같은 피해 문서(`dataset\sim_*`)를 `engine.recover` 로 다시 읽어 `report.html` 의 "1-3. 복합 복구" 표로 넣는다.
순수 Python 이라 전체 실행에 수 분이 더 걸릴 수 있다.

피해 문서를 만들 패밀리와 설정은 `modules\m1_simulator\simulator.py` 의 `RUNS` 에 있다.
단계별로 돌릴 때:

`dataset\originals` 에 정상 HWPX 를 넣고 차례로 실행한다.

```powershell
python modules\m1_simulator\dataset_report.py     # 원본 점검, 구조 통계
python modules\m4_evaluation\ceiling.py           # 복구 상한 예측
python modules\m1_simulator\simulator.py          # 피해 문서 만들기 (RUNS 전부, --run royal 로 하나만)
python modules\m2_detector\detector.py            # 전체 판정 요약
python modules\m3_recovery\extractor.py           # 전체 추출 요약
python modules\m4_evaluation\evaluate.py          # 판별 정확도, 복원율 채점 (dataset\sim_* 전부)
python modules\m4_evaluation\no_text.py           # 본문을 못 얻은 문서의 원인
```

파일 하나만 볼 때는 경로를 붙인다.

```powershell
python modules\m2_detector\detector.py dataset\sim_medusa_v4\H044_medusa.hwpx
python modules\m3_recovery\extractor.py dataset\sim_medusa_v4\H044_medusa.hwpx
python modules\common\footer.py dataset\sim_medusa_v4\H044_medusa.hwpx
```

## 테스트

```powershell
python tests\test_detector.py
python tests\test_footer.py
python tests\test_extractor.py
python tests\test_patterns.py
python tests\test_identify.py
python tests\test_engine.py
python tests\test_probe.py
python tests\test_deflate_family.py
```

## 결과: Medusa (원본 100개: 1MB 미만 50개, 1~20MB 50개)

아래는 패밀리를 넓히기 전에 Medusa 로 잰 값이다. 다른 패밀리의 값은 `python run_all.py` 로 다시 재서 채운다.

| | I=4 (1MB 미만) | I=512 (1~20MB) |
|---|---|---|
| 본문 복원율: 일반 ZIP 으로 열기 | 0.0% | 0.0% |
| 본문 복원율: 온전한 엔트리만 | 32.7% | 100.0% |
| 본문 복원율: 제안 방식 (부분손상 엔트리의 앞부분 포함) | 45.2% | 100.0% |
| 엔트리 복구율 (온전히 건진 것) | 26.2% | 76.1% |
| 이미지 복구율 (온전히 건진 것) | 3.7% | 89.4% |

- 비율은 문서별 값의 평균이다.
- 판정은 엔트리 2,528개 전부 정답과 일치했다 (정상 1,776, 부분손상 200, 암호화 1, 식별불가 551).
- 추출한 본문에 원본과 다른 글자는 없었다. 온전히 건진 엔트리 1,776개는 원본과 바이트 단위로 같았다.
- 본문을 얻지 못한 문서는 11개(모두 1MB 미만)이고, 그중 9개는 미리보기 텍스트가 남아 있었다.

## 넣지 않은 것과 이유

자료에서 값을 확인하지 못한 것은 만들지 않았다. 가정으로 채운 항목은 각 패턴 모듈의 `ASSUMED` 에 있다.

| 대상 | 넣지 않은 이유 | 있으면 넣을 수 있는 것 |
|---|---|---|
| LockBit 3.0 (Black) | 앞부분 전용이 아니라 0x20000 B 청크를 before / skip / after 그룹으로 나눠 암호화한다. 그룹별 청크 수를 정하는 파일 크기별 표가 원문(Calif)에서 그림으로만 실려 있어 값을 얻지 못했다. 그 값은 푸터의 암호화된 부분에 있어 피해 파일에서 읽을 수도 없다. 청크 크기도 자료가 갈린다 (0x20000 / 0x200000). | [Calif 글](https://calif.io/research/lockbit-v3)의 Grouping algorithm 표 (Appendix E) |
| LockBit 5.0 | 0x5000000 B 를 기준으로 방식이 갈린다는 것만 글에 있고, 암호화 비율과 꼬리 필드 크기는 그림에 있다 (ASEC). | 꼬리 구조와 크기별 규칙 |
| DarkSide AUTO 모드 | 파일 크기에 따라 건너뛰는 값이 바뀐다고만 나와 있고 규칙이 없다. FAST 와 FULL 만 만들었다. | 크기별 규칙 |
| DarkSide, BlackMatter 푸터 검증 | 푸터의 체크섬 계산법(반복 횟수, 출력 순서)을 확인하지 못했다. 판별은 푸터 길이와 남은 구조로 추정한다. | 체크섬 계산법 (판별을 '확정'으로 올릴 수 있다) |
| BlackMatter 큰 파일 옵션 | mdf, ndf, edb, mdb, accdb 확장자에만 적용된다. HWPX 와 무관하다. | - |
| HYFLOCK 10월 17일 이전 빌드 | '본문 + 24 B 길이·nonce 기록'이라는 것만 나와 있다. | 꼬리 구조 |
| Akira 2024년 Linux 변종 | 푸터 구조를 확인하지 못했다. | 꼬리 구조 |
| Agenda 2026 빌드 | 조각 위치를 정하는 규칙을 확인하지 못해 판별만 한다. | 조각 규칙 |

## 잘린 끝 조각

부분손상 section 은 XML 이 중간에서 끝난다. 이전에는 `</hp:t>` 까지 다 있는 글자만 썼고, 지금은 `<hp:t>` 가 열린 채 끝났을 때 그 안의 글자도 쓴다 (`modules/m3_recovery/extractor.py` 의 `KEEP_TAIL`).

- 쓰는 조건: XML 이 끝에서 잘린 경우만. 중간이 깨진 XML 이면 쓰지 않는다.
- 버리는 것: 반쯤 잘린 글자(UTF-8 한 글자의 일부), 반쯤 잘린 태그, 반쯤 잘린 `&amp;` 같은 표기.
- 끄는 법: `python app.py --no-tail`, `python modules/m3_recovery/extractor.py --no-tail`.
- 표시: `report.txt` 에 "잘린 끝 조각: section 이름, 글자 수", `summary.csv` 에 `tail_chars` 열.
- 효과: `run_all.py` 보고서의 "1-1. 잘린 끝 조각 포함 효과" 표에 넣기 전과 후가 나온다. 늘어나는 양은 부분손상 section 하나에 많아야 문장 조각 하나라서 복원율로는 거의 차이가 없다.

## 목차(중앙 디렉터리) 읽기

지금까지는 로컬 헤더(`PK\x03\x04`)만 찾아서 엔트리를 알았다. 헤더가 암호화된 엔트리는 있는지조차 몰랐다. 이제 파일 끝의 목차가 평문으로 남아 있으면 그것도 읽는다 (`modules/m2_detector/detector.py` 의 `USE_DIRECTORY`).

- 알게 되는 것: 원래 엔트리가 몇 개였는지, 잃은 엔트리의 이름과 크기. `report.txt` 의 `[목차]` 에 "원래 엔트리 N개 중 M개 복구"와 목록이 나온다.
- 헤더가 암호화된 엔트리의 위치: 데이터 시작 = 다음 엔트리의 헤더 위치 - 압축 크기. 데이터가 통째로 평문이면 CRC-32 로 확인해서 건진다.
- 목차를 믿는 조건: 구조가 온전히 읽히고, 암호화 구간과 겹치지 않고, 헤더로 찾은 엔트리가 모두 같은 위치로 들어 있을 때만.
- `summary.csv` 열: `directory_entries`(목차의 엔트리 수), `directory_only`(목차로만 아는 수), `directory_recovered`(그중 건진 수).

**측정 결과: 목차만으로는 복원율이 오르지 않는다.** 헤더와 데이터가 붙어 있어서, 헤더가 암호화되면 데이터 첫 바이트도 암호화돼 있고 deflate 는 처음부터 풀어야 하기 때문이다. `python modules/m4_evaluation/cd_gain.py` 가 원본만으로 이 이득을 예측한다 (합성 문서 10개: 13개 실행 모두 새로 건지는 엔트리 0개). 같은 스크립트가 "암호화 구간 뒤에 평문으로 남았지만 못 쓰는 section 데이터"의 비율도 보여 준다. 그것을 쓰려면 압축 스트림 중간부터 푸는 기법(deflate 재동기화)이 필요하고, 목차는 그때 엔트리의 끝 위치와 CRC 를 알려 주는 재료가 된다.

## 한계

- 피해 문서는 시뮬레이터로 만든 것이며 실제 랜섬웨어 피해 파일이 아니다. 암호문은 AES-256-CBC(Medusa, Royal)와
  AES-256-CTR(Rhysida, BlackCat, Agenda)로 만들었고 실제 패밀리의 알고리즘과 다를 수 있다.
  복구는 키와 암호문 내용을 쓰지 않으므로 결과에 영향이 없다. 푸터의 암호화된 키 자리는 가짜 값이다.
- BlackCat 과 Agenda 는 암호화 설정이 푸터에 평문으로 없어서, 관측된 설정 후보 중에서 고른다.
  후보에 없는 설정으로 암호화된 문서는 구간을 잘못 정할 수 있다 (후보: `identify.py` 의 `*_CANDIDATES`).
- Play 는 암호화 규칙이 자료마다 다르다 (실행 관찰: 청크를 하나 걸러 / 정적 분석: 첫·마지막 청크만). 둘 다 후보로 두고 증거로 고른다.
  푸터의 표식 16 B 값, 원본 크기를 얻는 방법, 패딩 여부는 자료에서 확인하지 못해 가정이다 (`modules/patterns/play.py` 의 `ASSUMED`).
- Akira 는 2023년 판(푸터 534 B) 기준이다. 2024년 Linux 변종은 푸터 구조를 확인하지 못했다.
- LockBit 2.0 의 푸터 길이(512 B)는 출처가 한 건이다. DarkSide 는 512 KB 보다 작은 파일, HYFLOCK 은 작은 파일의 기준 크기가 가정이다.
- DarkSide, BlackMatter, LockBit 2.0 은 푸터에 읽을 수 있는 표시가 없어 판별이 '추정'이고, 전체가 암호화된 작은 파일은 '미상'이 된다.
- Agenda 2022 는 푸터에 표시가 없어 평문으로 남은 구조가 없으면 '미상'이 된다. Agenda 2026 은 판별만 한다.
- Royal 은 약 5.2MB 이하, BlackCat Auto 는 10MB 이하, Rhysida 는 1MiB 미만이 전체 암호화라 복구 대상이 아니다.
- 8KB 미만과 20MB 이상 문서는 측정하지 않았다.
- "일반 ZIP 으로 열기"는 파이썬의 ZIP 기능으로 한 것이고 7-Zip 프로그램을 실행한 것이 아니다.
  "온전한 엔트리만"은 White Phoenix 의 방식을 직접 구현한 것이다.
- 변종 간격 추정은 푸터가 맞는 변종에서는 20건 모두 맞았지만, 푸터가 틀린 경우 40건 중 3건에서
  실제 암호화 구간을 놓쳤다 (증거가 부족한 문서).
- 크기를 데이터 뒤에 적는 ZIP(data descriptor)은 '판정불가'로 둔다. 측정한 100개에는 없었다.
- 기본 실행(`python app.py`)은 건진 엔트리를 파일로 내놓기만 한다. `header.xml` 이 100개 중 94개에서 유실되기 때문에
  본문을 건져도 그대로는 한글에서 열 수 없다. 다시 한글 문서로 묶으려면 `--rebuild` 를 쓴다 (아래). 그때도 유실된 서식은
  복구되지 않고 빈 틀의 서식으로 대신한다.

## 복합 복구와 재조립 (추가 기능)

목차 탐색 결과에 DEFLATE 부분 복구(손상 구간 뒤쪽 읽기)를 결합하고, 건진 내용을 새 HWPX 로 재조립한다.
옵션을 주지 않으면 기존 동작과 `summary.csv` 는 그대로다.

```powershell
python app.py --rebuild                                                    # input 폴더 전체
python modules\m3_recovery\recover_document.py <피해 문서> --out <폴더>     # 문서 1개만
```

`output\<이름>\rebuild\` 에 재조립본 두 개와 본문(`_복구_본문.txt`), 보고서(`_복구_보고서.json`)가 나온다.

- `_복구_strict.hwpx`: CRC-32 로 확인된 엔트리와, 부분손상 본문 중 완전히 닫힌 마지막 문단까지만 싣는다.
- `_복구_extended.hwpx`: strict 에 더해, 암호화 구간 뒤쪽에서 읽힌 글을 문서 끝 부록으로 싣는다. 읽지 못한 자리는 `□` 로 남긴다.
- 도구가 써 넣은 문단은 모두 `[복구 도구]` 로 시작한다. 빈 틀에서 가져온 엔트리는 보고서에 `template` 로 표시하고 복구량에 넣지 않는다.

건진 내용에는 신뢰 등급이 붙는다.

| 등급 | 뜻 |
|---|---|
| Complete | 크기와 CRC-32 가 헤더(또는 목차) 값과 일치 |
| Partial | 암호화 구간 앞의 정상 부분 (CRC 로는 확인 못 함) |
| Resync | 암호화 구간 뒤에서 읽은, 여는 태그부터 닫는 태그까지 모든 바이트가 확정된 글자 요소 |
| Fragment | 확정된 글자지만 요소 경계나 본문 안 위치를 확인하지 못한 조각 |

### 결과와 말할 때 주의할 점

`docs/FINAL_REPORT.md` 의 값이다. 지금 `dataset\originals` 의 원본 100개로 시뮬레이터 피해 문서(`dataset\sim_*`)를 만들어
`python run_all.py` 로 쟀다 (13개 설정, 문서 1,300개, 오류 0, 2026-12-14). 조각 품질과 구간 자체 계산은 `evaluate_flow.py`, `evaluate_probe.py` 로 쟀다. 같은 값이 `report.html` 의 "1-3. 복합 복구" 표와
`results\evaluation\engine\docs_<실행 이름>_victims.csv` 에 있다.

| 설정 | 글자 합산: 기존 → 완성 요소 → 조각 포함 | 늘어난 문서 |
|---|---|---|
| Rhysida | 38.63 → 41.68 → 42.92% | 8 (요소 기준 3) |
| Medusa | 80.69 → 80.69 → 82.86% | 22 |
| PLAY Alternate | 22.30 → 22.30 → 25.33% | 3 |
| Akira (2,000,000 B 이하) | 43.30 → 43.30 → 45.25% | 2 |
| BlackMatter | 64.77 → 64.77 → 65.28% | 1 |
| 나머지 (Royal, DarkSide, HYFLOCK, LockBit 2.0, BlackCat, PLAY first/last, Agenda 2종, Akira 큰 파일) | 변화 없음 | 0 |

- **완성된 글자 요소(Resync) 기준으로 늘어난 것은 사실상 Rhysida 하나다** (문서 3개, 41,434자). 나머지 증가는 문자 조각(Fragment)이다.
- **증가는 소수 문서에 몰려 있다.** 문서 평균으로는 최대 +3.19%p (Medusa) 다. Rhysida 증가분의 약 78% 가 문서 2개에서 나왔다.
- **'조각 포함'은 별도 지표다.** 위 "결과: Medusa" 표의 '제안 방식' 복원율과 더하거나 같은 뜻으로 쓰면 안 된다.
  조각은 본문의 원래 위치에 넣지 못하고 extended 재조립본의 부록에만 실린다.
- **건진 글자 가운데 원본에 없는 것은 없었다.** 요소 0건, 조각 0자, 재조립본의 본문과 부록 0자.
- **건진 조각은 대부분 짧다.** 토막 길이 중앙값 5자, 10자 이상 토막에 든 글자는 35.2%, 부록의 이은 글 100자당 `□` 가 12.4개다.
  조각 글자 수가 가장 많은 Rhysida 가 읽기에는 가장 나쁘다 (중앙값 4자). "조각 글자 수"만으로 복구 품질을 말하면 안 된다.
- **문서 1,300개 중 2개가 2초를 넘었다** (3.9초, 12.3초). 나머지는 1.6초 이하다 (최대 4개를 동시에 돌리며 잰 값).
- 암호화 구간을 모르는 문서에서 구간을 스스로 계산해도 13개 설정 중 12개에서 결과가 같다 (놓친 손상 0 B). Medusa 만 조각 이득을 얻지 못한다.
- 재조립본은 전 설정에서 ZIP·XML 검사를 통과했다. 지금 원본 세트의 재조립본은 한글에서 아직 열어 보지 않았다
  (직접 열어 본 것은 다른 원본 세트의 3개뿐이다). 서식·표·이미지 배치는 복구되지 않는다.
- 피해 문서는 시뮬레이터로 만든 것이며 실제 랜섬웨어 피해 파일이 아니다.
- 재동기화와 목차 활용은 선행 기술(Brown, DFRWS 2011 / White Phoenix / ZIP 규격)을 HWPX 에 적용한 것이다.

`results\evaluation\engine\docs_<실행 이름>.csv`(이름에 `_victims` 가 없는 것)와 `FINAL_REPORT.md` 부록 A 는 다른 원본 세트(H001~H100)로,
암호화 구간을 고정 바이트로 덮어 잰 이전 값이다. 위 값과 섞어 쓰지 않는다.

구조와 파일 목록은 `docs/COMBINED_RECOVERY.md`, 결과 전체와 한계는 `docs/FINAL_REPORT.md` 에 있다.
`.gitignore` 에 `results/` 가 들어 있다. 이미 올라가 있는 결과 파일은 다시 재면 바뀐 것으로 잡히지만, 새로 생긴 결과 파일은 `git add -f` 로 넣어야 올라간다.
