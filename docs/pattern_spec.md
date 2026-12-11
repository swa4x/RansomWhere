# 패턴 틀과 약속

세 사람이 만드는 패턴 함수를 한 모양으로 맞추기 위한 규칙이다.
이 모양을 지키면 3일차에 고칠 것 없이 `ceiling.py`(복구 상한)에 바로 꽂힌다.

## 1. 패턴 함수가 하는 일

**원본 파일 크기를 받아서, 어디가 암호화되는지 구간 목록을 돌려준다.** 그것만 한다.

```python
def royal_partial(size: int, params: dict | None = None) -> list[tuple[int, int]]:
    ...
royal_partial(10_000_000)
# → [(0, 500000), (1000000, 1500000), ..., (9000000, 9500000)]
```

이 구간 목록(`ranges`)은 m2 `detector.classify(entry, ranges)`와 m4 `ceiling.py`가 이미 쓰는 형식과 같다.

패턴 함수가 **하지 않는 일**: 파일 읽기, 실제 암호화, 키, 푸터 만들기. 이런 것은 모듈 상수로 적어 두기만 한다.

## 2. 약속

| # | 약속 | 예 |
|---|---|---|
| 1 | 구간은 **원본 파일 기준** `(시작, 끝)`이고 **끝은 포함하지 않는다** | `(0, 4096)` = 0~4095번 바이트 |
| 2 | 단위는 항상 **바이트, 정수**. MB, MiB, 퍼센트를 구간에 쓰지 않는다 | 2MiB → `2 * 1024 * 1024` |
| 3 | 시작 순으로 정렬하고, 겹치거나 맞닿은 구간은 합친다. 끝은 `size`를 넘지 않는다 | 마지막에 `normalize(ranges, size)`를 부르면 해결 |
| 4 | `size == 0`이면 `[]`. 같은 입력이면 항상 같은 결과 (난수 금지) | |
| 5 | 설정값은 `params`로 받고, 기본값은 `DEFAULTS`에 **출처와 함께** 적는다. 모르는 키가 들어오면 에러 | `merge_params(DEFAULTS, params)` |
| 6 | **확인 못 한 값**은 기본값을 정해 두되 `ASSUMED`에 이름을 넣는다 | `ASSUMED = {"head_bytes"}` |
| 7 | 이름은 `<패밀리>_<모드>`, 소문자 영어. 모드 이름은 자료에 나온 말 그대로 쓴다 | `akira_spot`, `agenda_percent`, `blackcat_dotpattern` |
| 8 | 푸터, 파일이 늘어나는 단위는 구간에 넣지 않고 상수로 적는다 | `FOOTER_SIZE = 528`, `PAD_TO = 16` |
| 9 | 출처는 두 개 이상 `SOURCES`에 적는다. 자료끼리 다르면 둘 다 적고 어느 쪽을 기본으로 했는지 docstring에 쓴다 | |

## 3. 파일 만드는 순서

1. `modules/patterns/_template.py`를 복사해서 `<패밀리>.py`로 이름을 바꾼다. 예: `akira.py`
2. 맨 위 docstring에 규칙과 출처(자료 이름, 쪽, 그림 번호)를 적는다.
3. `FAMILY`, `FOOTER_SIZE`, `PAD_TO`, `SOURCES`, `DEFAULTS`, `ASSUMED`를 채운다.
4. 모드마다 함수를 하나씩 만들고 `MODES`에 넣는다.
5. `modules/patterns/__init__.py`의 `FAMILIES`에 모듈을 추가한다.
6. `tests/test_patterns.py`에 패밀리 class를 추가한다. 아래 4번을 참고한다.
7. `python tests/test_patterns.py`가 전부 OK인지 확인한다.

완성된 예시는 `medusa.py`(기준 구현)와 `royal.py`(출처와 가정을 표시하는 방법)를 보면 된다.

## 4. 테스트 쓰는 법

**공통 검사는 자동이다.** `__init__.py`에 등록만 하면 아래 크기 목록으로 형식, 결정성, 설정 오타를 검사한다.

```
0, 1, 15, 16, 17, 4095, 4096, 4097, 8KB±1, 1MB±1, 5,244,992~5,245,001, 10MB, 20MB±1, 100MB
```

패밀리 기준값이 이 목록에 없으면 `SIZES`에 추가한다. 예를 들어 Akira의 기준 크기 ±1 같은 것이다.

**패밀리 class에는 손으로 계산한 예시를 넣는다.** 최소한 다음을 넣는다.

- 출처의 수식이나 그림으로 **직접 계산한 예시 2개 이상**. 주석에 출처 쪽/그림 번호를 적는다.
- **기준 크기 경계** 바로 아래와 바로 위.
- 설정값을 바꿨을 때 결과가 달라지는 예시 1개.

패턴 함수 결과를 그대로 복사해서 기댓값으로 쓰면 안 된다. 그러면 함수가 틀려도 테스트가 통과한다.

## 5. 3일차: 복구 상한 측정

원본만 있으면 바로 잴 수 있다. 피해 문서를 만들 필요가 없다.

```powershell
python modules\m4_evaluation\ceiling.py                                       # 지금까지처럼 Medusa
python modules\m4_evaluation\ceiling.py --pattern royal_partial               # 패턴 이름만 바꾸면 됨
python modules\m4_evaluation\ceiling.py --pattern royal_partial --param percent=30
```

결과는 `results\evaluation\ceiling_<패턴>.csv`에 저장된다.

## 6. 누가 무엇을 만드나

| 담당 | 파일 | 패턴 (예상 이름) |
|---|---|---|
| 최윤희 | `lockbit.py`, `darkside.py`, `blackmatter.py`, `hyflock.py` | `lockbit_head`, `darkside_fast`, `darkside_full`, `blackmatter_head`, `hyflock_prefix` (구현됨) |
| 강미연 | `akira.py`, `play.py` | `akira_part`, `akira_spot`, `akira_auto`, `play_alternate`, `play_firstlast` (구현됨) |
| 김지민 (완료) | `medusa.py`, `royal.py`, `blackcat.py`, `agenda.py`, `rhysida.py` | `medusa_interval`, `royal_partial`, `blackcat_full`, `blackcat_headonly`, `blackcat_dotpattern`, `blackcat_smartpattern`, `blackcat_advancedsmartpattern`, `blackcat_auto`, `agenda_fast`, `agenda_percent`, `agenda_skipstep`, `rhysida_chunk` |

윤희, 미연 쪽 패턴 이름은 만들면서 바뀌어도 된다. 약속 7번만 지키면 된다.

`blackcat_headonly`의 기본값 N은 zip 자료와 웹 원문에서 확인하지 못해 임시 값(1MiB)이다. 값이 나오면 `blackcat.py`의 `DEFAULTS_HEAD`를 바꾼다.
각 파일의 `ASSUMED`에 확인 못 한 항목이 적혀 있다.

## 7. 패턴이 쓰이는 곳

| 쓰는 곳 | 하는 일 |
|---|---|
| `m4_evaluation/ceiling.py` | 원본만으로 복구 상한 예측 |
| `m1_simulator/simulator.py` | 구간을 암호문으로 바꾸고 패밀리별 푸터를 붙여 피해 문서를 만든다. `PAD_TO`가 16이면 AES-256-CBC, 1이면 AES-256-CTR |
| `common/identify.py` | 피해 문서의 푸터로 패밀리를 정하고, 패턴 함수로 암호화 구간을 계산한다 |

패턴 모듈은 `common`을 쓰지 않는다. 구간 계산은 만드는 쪽(m1)과 판정하는 쪽(identify)이 같은 패턴 함수를 쓰므로,
구간이 맞는지는 `tests/test_patterns.py`의 손계산 예시로 확인한다. 푸터는 만드는 코드(m1)와 읽는 코드(identify)를 따로 짠다.

## 8. 푸터 약속 (판별에 필요한 조사 항목)

패밀리를 판별하고 복구하려면 구간 규칙 말고도 **파일 끝에 무엇이 붙는지**를 알아야 한다. 조사할 때 아래를 함께 적는다.

| # | 조사할 것 | 어디에 적나 | 예 |
|---|---|---|---|
| 1 | 푸터 길이 (고정인지, 가변인지) | `FOOTER_SIZE` | Royal 528, BlackCat 268 |
| 2 | 푸터 안의 필드 배치 (위치, 길이) | `FOOTER_SIZE` 옆 주석 | Rhysida: 키 0x200 + 길이 4 + IV 0x200 + 길이 4 + 버전 4 |
| 3 | 패밀리를 알아볼 표시 (고정 문자열, 고정 값, 반복되는 값) | 주석 + `identify.py` | Medusa `MEDUSA`, BlackCat 앞뒤 같은 표식 |
| 4 | 원본 크기를 얻는 방법 (푸터에 평문으로 있는지, 파일 크기에서 빼는지) | 주석 | Rhysida: 파일 크기 - 1036 |
| 5 | 암호화 설정(모드, 비율, 간격)이 푸터에 평문으로 있는지 | 주석 | Royal: -ep 값 8 B / BlackCat: 암호화된 JSON 안 |
| 6 | 암호화 뒤 파일이 늘어나는 단위와 위치 | `PAD_TO` | Royal: 16의 배수까지 0으로 채움 |
| 7 | 설정이 푸터에 없으면, 실제로 관측된 설정값 | `identify.py`의 후보 목록 | BlackCat SmartPattern `[10485760, 10]` |

새 패밀리를 판별에 붙이는 순서

1. `modules/common/identify.py`에 `read_<패밀리>(data)`를 만든다. 푸터 모양이 맞으면 원본 크기와 내용 끝 위치를 돌려준다.
2. `identify()`에 그 패밀리 분기를 넣는다. 설정이 푸터에 있으면 패턴 함수로 구간을 바로 계산하고,
   없으면 `<패밀리>_CANDIDATES`에 (모드 이름, 패턴, 설정)을 적어 `from_candidates`로 고른다.
3. `modules/m1_simulator/simulator.py`에 `footer_<패밀리>`를 만들고 `RUNS`에 한 줄 넣는다.
4. `tests/test_identify.py`의 A에 손으로 만든 푸터 예시를 넣는다.

## 9. 아직 하지 않는 것

- LockBit 2.0, DarkSide(FAST·FULL), BlackMatter, HYFLOCK(10월 17일 빌드)은 `lockbit_head`, `darkside_fast`, `darkside_full`, `blackmatter_head`, `hyflock_prefix` 로 구현했다.
- LockBit 3.0 은 넣지 않았다. 파일 크기별 before / after / skip 값 표를 원문(Calif, 그림)에서 얻지 못했기 때문이다. 표를 얻으면 `lockbit.py` 에 `lockbit_groups` 로 추가한다. 이유는 `lockbit.py` 맨 위와 README 의 '넣지 않은 것과 이유'에 적었다.
- DarkSide AUTO, LockBit 5.0, BlackMatter 큰 파일 옵션도 같은 표에 이유를 적고 넣지 않았다.
- Akira 는 `akira_part`(소형), `akira_spot`(대형), `akira_auto`(크기로 선택)로 구현했다. 이름은 복호화 스크립트의 모드 이름(part, spot)을 따랐다.
- Play 는 규칙이 자료마다 달라 `play_alternate`, `play_firstlast` 두 모드로 두었다. 확정되면 하나를 지운다.
- Agenda 2026 빌드는 판별만 한다. 조각 위치를 정하는 규칙을 확인하지 못했다.
- Agenda 2022 는 푸터에 표시가 없어, 남은 구조(로컬 헤더, 목차 끝 표시)가 없는 문서는 '미상'으로 판별된다.
- BlackCat HeadOnly 는 N 값을 확인하지 못해 판별 후보에 넣지 않았다.
