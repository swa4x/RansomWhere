# 데이터셋 점검 결과 (자동 생성)

`python modules/m1_simulator/dataset_report.py` 가 `dataset/originals` 를 읽어 만든 문서다.

## 1. 샘플 점검

- 전체 100개: 사용 가능 100개, 중복 0개, 부적합 0개
- 크기를 데이터 뒤에 적는(data descriptor) 엔트리가 있는 문서: 0개


| 크기 구간 | 문서 수 | 엔트리 수(중앙값) | section 수(중앙값) | 이미지 수(중앙값) |
|---|---|---|---|---|
| 8KB 미만 (I=1) | 0 | - | - | - |
| 8KB~1MB (I=4) | 50 | 11 | 1 | 0 |
| 1MB~20MB (I=512) | 50 | 24 | 1 | 12 |
| 20MB 이상 | 0 | - | - | - |

## 2. 엔트리 구성

| 종류 | 들어 있는 문서 | 엔트리 수 | 무압축(0) | deflate(8) | 압축 크기 중앙값 | 12,288 B 초과 |
|---|---|---|---|---|---|---|
| mimetype | 100/100 | 100 | 100 | 0 | 19 B | 0 (0%) |
| version.xml | 100/100 | 100 | 100 | 0 | 310 B | 0 (0%) |
| header.xml | 100/100 | 100 | 0 | 100 | 10,896 B | 45 (45%) |
| section*.xml | 100/100 | 153 | 0 | 153 | 14,861 B | 89 (58%) |
| content.hpf | 100/100 | 100 | 0 | 100 | 785 B | 0 (0%) |
| settings.xml | 100/100 | 100 | 0 | 100 | 340 B | 0 (0%) |
| PrvText.txt | 100/100 | 100 | 0 | 100 | 1,048 B | 0 (0%) |
| PrvImage | 100/100 | 100 | 100 | 0 | 47,861 B | 95 (95%) |
| META-INF/* | 100/100 | 300 | 0 | 300 | 265 B | 0 (0%) |
| BinData 이미지 | 63/100 | 1312 | 805 | 507 | 22,454 B | 906 (69%) |
| BinData 기타 | 4/100 | 8 | 0 | 8 | 90,802 B | 8 (100%) |
| 그 밖 | 23/100 | 55 | 0 | 55 | 71 B | 0 (0%) |

12,288 B(3블록)는 간격 I=4 에서 평문이 이어지는 최대 길이다. 압축 크기가 이보다 큰 엔트리는 1MB 미만 문서에서 반드시 암호화 블록에 걸린다.

## 3. 첫 블록(0 ~ 4,096 B)에 헤더가 있는 엔트리

Medusa 는 첫 블록을 항상 암호화하므로 여기 헤더가 있는 엔트리는 피해 문서에서 찾을 수 없다.

| 종류 | 엔트리 수 |
|---|---|
| mimetype | 100 |
| version.xml | 100 |
| header.xml | 94 |
| BinData 이미지 | 8 |
| section*.xml | 2 |

## 4. 엔트리가 놓인 순서 (종류가 바뀌는 지점만)

- 36개 문서: mimetype → version.xml → header.xml → section*.xml → PrvText.txt → settings.xml → PrvImage → META-INF/* → content.hpf → META-INF/*
- 34개 문서: mimetype → version.xml → header.xml → BinData 이미지 → section*.xml → PrvText.txt → settings.xml → PrvImage → META-INF/* → content.hpf → META-INF/*
- 10개 문서: mimetype → version.xml → header.xml → BinData 이미지 → section*.xml → BinData 이미지 → section*.xml → PrvText.txt → 그 밖 → settings.xml → PrvImage → META-INF/* → content.hpf → META-INF/*
- 5개 문서: mimetype → version.xml → header.xml → BinData 이미지 → section*.xml → PrvText.txt → 그 밖 → settings.xml → PrvImage → META-INF/* → content.hpf → META-INF/*
- 3개 문서: mimetype → version.xml → BinData 이미지 → header.xml → BinData 이미지 → section*.xml → PrvText.txt → settings.xml → PrvImage → META-INF/* → content.hpf → META-INF/*
