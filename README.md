# HWPX-Recovery

Medusa 랜섬웨어의 간헐 암호화로 손상된 HWPX 문서에서, 키 없이 남아 있는 본문과 이미지를 꺼내는 PoC.

## 폴더 구조

```
HWPX-Recovery/
├── app.py                      통합 진입점: input → 판정 → 추출 → output + 리포트
├── modules/
│   ├── common/
│   │   ├── hwpx_core.py        간격표, 암호화 구간, 로컬 헤더 찾기, 부분 압축 해제
│   │   └── footer.py           푸터 읽기, 변종 간격 추정
│   ├── m1_simulator/
│   │   ├── simulator.py        원본 → 피해 문서 + 라벨
│   │   └── dataset_report.py   원본 점검, 구조 통계
│   ├── m2_detector/
│   │   └── detector.py         엔트리 식별, 4상태 판정, CRC-32 확인
│   ├── m3_recovery/
│   │   └── extractor.py        본문 텍스트·이미지 추출
│   └── m4_evaluation/
│       ├── ceiling.py          복구 상한 (원본만으로 예측)
│       ├── evaluate.py         복원율 채점, 방식 비교
│       └── no_text.py          본문을 못 얻은 문서의 원인
├── tests/                      test_detector.py, test_footer.py, test_extractor.py
├── input/                      분석할 피해 문서를 넣는 곳
├── output/                     복구 결과가 나오는 곳
├── dataset/                    originals(원본), sim_medusa_v4(피해 문서 + labels)
├── results/                    측정 결과 (csv)
└── docs/                       structure_analysis.md, dataset_report.md
```

`common` 은 m2 ~ m4 가 함께 쓴다. `m1_simulator` 는 일부러 `common` 을 쓰지 않는다.
만드는 쪽과 판정하는 쪽이 같은 코드를 쓰면 규칙이 틀려도 테스트로 드러나지 않기 때문이다.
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

문서마다 `output\<이름>\` 에 `report.txt`(판정표와 추출 결과), `_text.txt`(본문), `_preview.txt`(미리보기 텍스트),
건진 엔트리 파일이 나온다. 앞부분만 건진 엔트리는 이름 끝에 `.partial` 이 붙는다. 전체 요약은 `output\summary.csv`.

## 실험 순서

`dataset\originals` 에 정상 HWPX 를 넣고 차례로 실행한다.

```powershell
python modules\m1_simulator\dataset_report.py     # 원본 점검, 구조 통계
python modules\m4_evaluation\ceiling.py           # 복구 상한 예측
python modules\m1_simulator\simulator.py          # 피해 문서 만들기
python modules\m2_detector\detector.py            # 전체 판정 요약
python modules\m3_recovery\extractor.py           # 전체 추출 요약
python modules\m4_evaluation\evaluate.py          # 복원율 채점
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
```

## 결과 (원본 100개: 1MB 미만 50개, 1~20MB 50개)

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

## 한계

- 피해 문서는 시뮬레이터로 만든 것이며 실제 Medusa 피해 파일이 아니다.
- 8KB 미만과 20MB 이상 문서는 측정하지 않았다.
- "일반 ZIP 으로 열기"는 파이썬의 ZIP 기능으로 한 것이고 7-Zip 프로그램을 실행한 것이 아니다.
  "온전한 엔트리만"은 White Phoenix 의 방식을 직접 구현한 것이다.
- 변종 간격 추정은 푸터가 맞는 변종에서는 20건 모두 맞았지만, 푸터가 틀린 경우 40건 중 3건에서
  실제 암호화 구간을 놓쳤다 (증거가 부족한 문서).
- 크기를 데이터 뒤에 적는 ZIP(data descriptor)은 '판정불가'로 둔다. 측정한 100개에는 없었다.
- 건진 엔트리를 다시 한글 문서로 묶는 기능은 없다. `header.xml` 이 100개 중 94개에서 유실되기 때문에
  본문을 건져도 그대로는 한글에서 열 수 없다.