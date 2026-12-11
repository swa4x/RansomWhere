"""
test_patterns.py — 패턴 함수 테스트 (팀 공통)

 A. 모든 패턴 공통 약속: 같은 크기 목록으로 돌려서 형식·결정성·설정 오타 검사
    → 새 패턴을 patterns/__init__.py 에 등록하기만 하면 자동으로 검사된다
 B. 패밀리별 손계산 예시: 출처의 수식·그림으로 직접 계산한 값과 비교
    → 패밀리마다 class 를 하나 추가한다 (예시 최소 2개 + 경계값)

실행:  python tests/test_patterns.py
"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "modules"))
sys.path.insert(0, str(ROOT / "modules" / "common"))
from patterns import ALL, get_pattern, module_of                 # noqa: E402
from patterns.base import encrypted_bytes, normalize, validate  # noqa: E402

KB, MB = 1024, 1024 * 1024

# 공통 테스트 크기: 0, 아주 작은 값, 블록·16 경계, 자주 나오는 기준값 ±1, 큰 값
SIZES = sorted({
    0, 1, 15, 16, 17, 4095, 4096, 4097, 8 * KB - 1, 8 * KB, 8 * KB + 1,
    MB - 1, MB, MB + 1, 2 * MB - 1, 2 * MB, 3 * MB - 1, 3 * MB, 4 * MB - 1, 4 * MB, 4 * MB + 1,
    10 * MB + 1, 100 * MB + 1, 5_244_992, 5_244_993, 5_245_000, 5_245_001,
    10 * MB, 20 * MB - 1, 20 * MB, 100 * MB,
})


# ---------------------------------------------------------------- A. 공통 약속
class TestContract(unittest.TestCase):
    def test_format_all_sizes(self):
        for name, func in ALL.items():
            for size in SIZES:
                with self.subTest(pattern=name, size=size):
                    validate(func(size), size)

    def test_empty_file(self):
        for name, func in ALL.items():
            with self.subTest(pattern=name):
                self.assertEqual(func(0), [])

    def test_deterministic(self):
        for name, func in ALL.items():
            with self.subTest(pattern=name):
                self.assertEqual(func(10 * MB), func(10 * MB))

    def test_unknown_param_rejected(self):
        for name, func in ALL.items():
            with self.subTest(pattern=name):
                with self.assertRaises(ValueError):
                    func(10 * MB, {"no_such_setting": 1})

    def test_module_metadata(self):
        for name in ALL:
            module = module_of(name)
            with self.subTest(pattern=name):
                self.assertTrue(name.startswith(module.FAMILY + "_"), "이름은 <패밀리>_<모드>")
                self.assertGreaterEqual(len(module.SOURCES), 1)
                self.assertIsInstance(module.ASSUMED, set)

    def test_normalize(self):
        self.assertEqual(normalize([(10, 20), (0, 5), (5, 8), (18, 30)], 25), [(0, 8), (10, 25)])


# ---------------------------------------------------------------- B. Medusa
class TestMedusa(unittest.TestCase):
    f = staticmethod(get_pattern("medusa_interval"))

    def test_small_is_full(self):                 # 8KB 미만: I=1 → 전부
        self.assertEqual(self.f(8 * KB - 1), [(0, 8 * KB - 1)])

    def test_three_blocks(self):                  # 10,000 B: I=4, 블록 0,1,2 → 0번 + 마지막(2번)
        self.assertEqual(self.f(10_000), [(0, 4096), (8192, 10_000)])

    def test_same_as_existing_core(self):         # 지금까지 검증된 hwpx_core 와 같아야 함
        from hwpx_core import encrypted_ranges, interval_for
        for size in SIZES + [12_345, 3 * MB + 7, 25 * MB]:
            with self.subTest(size=size):
                expected = normalize(encrypted_ranges(size, interval_for(size)), size)
                self.assertEqual(self.f(size), expected)


# ---------------------------------------------------------------- B. Royal
class TestRoyal(unittest.TestCase):
    f = staticmethod(get_pattern("royal_partial"))

    def test_full_limit_boundary(self):           # ROUNDUP16 후 5,245,000 이하면 전체 (그림 13)
        self.assertEqual(self.f(5_244_992), [(0, 5_244_992)])
        self.assertEqual(len(self.f(5_244_993)), 10)   # 올리면 5,245,008 → 부분 암호화

    def test_ep_100_is_full(self):
        self.assertEqual(self.f(10_000_000, {"percent": 100}), [(0, 10_000_000)])

    def test_ep_50(self):                         # N = M = 500,000 (그림 14 손계산)
        ranges = self.f(10_000_000)
        self.assertEqual(ranges[0], (0, 500_000))
        self.assertEqual(ranges[1], (1_000_000, 1_500_000))
        self.assertEqual(ranges[-1], (9_000_000, 9_500_000))
        self.assertEqual(encrypted_bytes(ranges), 5_000_000)

    def test_ep_5_not_zero(self):                 # 실수 나눗셈이라 5/10 이 0 이 되지 않음
        ranges = self.f(10_000_000, {"percent": 5})
        self.assertEqual(ranges[0], (0, 50_000))
        self.assertEqual(ranges[1], (1_000_000, 1_050_000))

    def test_invalid_ep_becomes_50(self):         # 0 이하, 100 초과 → 50 (7쪽)
        self.assertEqual(self.f(10_000_000, {"percent": 0}), self.f(10_000_000))
        self.assertEqual(self.f(10_000_000, {"percent": 150}), self.f(10_000_000))



# ---------------------------------------------------------------- B. BlackCat (VB2022 그림 3, 5)
class TestBlackCat(unittest.TestCase):
    auto = staticmethod(get_pattern("blackcat_auto"))

    def test_auto_10mb_full(self):                # 10MB 이하 Full
        self.assertEqual(self.auto(10 * MB), [(0, 10 * MB)])

    def test_auto_extension_full(self):           # 목록에 있는 확장자는 크기와 상관없이 Full
        self.assertEqual(self.auto(50 * MB, {"extension": "pdf"}), [(0, 50 * MB)])

    def test_auto_hwpx_uses_size_rule(self):      # hwpx 는 목록에 없음 → 50MB 는 ASP[10MiB, 30, 2]
        # 나머지 40MiB 를 2블록(20MiB)으로, 각 블록 앞 30% = 6MiB. 첫 블록은 앞 10MiB 와 붙음
        self.assertEqual(self.auto(50 * MB, {"extension": "hwpx"}),
                         [(0, 16 * MB), (30 * MB, 36 * MB)])

    def test_auto_200mb(self):                    # ASP[24MiB, 10, 5]: 나머지 176MiB / 5 블록
        ranges = self.auto(200 * MB)
        block = (200 * MB - 25165824) // 5
        self.assertEqual(ranges[0], (0, 25165824 + block * 10 // 100))
        self.assertEqual(len(ranges), 5)

    def test_auto_20gb_dotpattern(self):          # DotPattern[100MiB, size/10 - 100MiB] → 10% 정도
        size = 20 * 1024 * MB
        ranges = self.auto(size)
        self.assertEqual(ranges[:2], [(0, 100 * MB), (size // 10, size // 10 + 100 * MB)])

    def test_auto_unit_mb_or_mib(self):           # 10,200,000 B: MiB 기준이면 10MB 이하(Full), MB 기준이면 초과(ASP)
        size = 10_200_000
        self.assertEqual(self.auto(size), [(0, size)])
        self.assertEqual(self.auto(size, {"mb": 1_000_000}), [(0, size)])   # 앞 10,485,760 이 파일보다 커서 결과는 전체
        size = 12 * MB                              # 두 기준 모두 ASP[10MiB, 30, 2]: 나머지 2MiB / 2 블록, 각 앞 30%
        self.assertEqual(self.auto(size, {"mb": 1_000_000}), self.auto(size))

    def test_auto_500mib_unencrypted_ratio(self):  # VB2022 실험: 500MB 파일의 암호화 안 된 비율 85.68%
        size = 500 * MB
        left = 1 - encrypted_bytes(self.auto(size)) / size
        self.assertAlmostEqual(left, 0.8568, places=4)

    def test_smartpattern_observed(self):         # 관측값 [10485760, 10]: 20MiB → 나머지 10MiB 의 10% 블록(1MiB), 각 앞 10%
        f = get_pattern("blackcat_smartpattern")
        ranges = f(20 * MB)
        block = 10 * MB * 10 // 100
        self.assertEqual(ranges[0], (0, 10 * MB + block * 10 // 100))
        self.assertEqual(ranges[1], (10 * MB + block, 10 * MB + block + block * 10 // 100))
        self.assertEqual(len(ranges), 10)

    def test_dotpattern(self):
        f = get_pattern("blackcat_dotpattern")
        self.assertEqual(f(100, {"n": 10, "y": 20}), [(0, 10), (30, 40), (60, 70), (90, 100)])

    def test_smartpattern(self):                  # N=100, 나머지 1000 → 블록 100, 각 앞 50%
        f = get_pattern("blackcat_smartpattern")
        expected = [(0, 150)] + [(100 + 100 * k, 150 + 100 * k) for k in range(1, 10)]
        self.assertEqual(f(1100, {"n": 100, "p": 50}), expected)


# ---------------------------------------------------------------- B. Agenda (Trend Micro 그림 12~16)
class TestAgenda(unittest.TestCase):
    def test_fast(self):                          # fast=1 → 앞 0x200000
        self.assertEqual(get_pattern("agenda_fast")(10 * MB), [(0, 0x200000)])
        self.assertEqual(get_pattern("agenda_fast")(MB), [(0, MB)])

    def test_percent_figure16(self):              # Total size 88,082,336 = 원본 88,081,824 + 꼬리 512, n=1, p=1
        ranges = get_pattern("agenda_percent")(88_082_336 - 512)
        self.assertEqual(ranges[0], (0, 0x200000))
        # 그림 16: 0x200000 ~ 0x2D70B1 이 평문 (880,818 B), 0x2D70B2 부터 다시 암호문
        self.assertEqual(ranges[1][0], 0x2D70B2)

    def test_percent_p10(self):                   # (크기 // 100) x p: 1,000,099 B, p=10 → 100,000 (크기 x 10 // 100 이면 100,009)
        ranges = get_pattern("agenda_percent")(1_000_099, {"n": 1, "p": 10, "unit": 1000})
        self.assertEqual(ranges[:2], [(0, 1000), (101_000, 102_000)])

    DARK_ATLAS = {"n": 10, "p": 5, "unit": MB, "overrun": 1, "gap_or_unit": True}

    def test_dark_atlas_30mib(self):              # 조사 문서 4쪽: 간격 1,572,860, 시작 0 / 12,058,620 / 24,117,240
        ranges = get_pattern("agenda_percent")(30 * MB, self.DARK_ATLAS)
        self.assertEqual(ranges, [(0, 11 * MB), (12_058_620, 12_058_620 + 11 * MB), (24_117_240, 30 * MB)])

    def test_dark_atlas_20mib_or(self):           # 간격 1,048,575 → OR 보정 뒤 2,097,151, 시작 0 / 12,582,911
        ranges = get_pattern("agenda_percent")(20 * MB, self.DARK_ATLAS)
        self.assertEqual(ranges, [(0, 11 * MB), (12_582_911, 20 * MB)])

    def test_dark_atlas_40mib(self):              # 간격 2,097,150, 시작 0 / 12,582,910 / 25,165,820 / 37,748,730
        ranges = get_pattern("agenda_percent")(40 * MB, self.DARK_ATLAS)
        self.assertEqual([r[0] for r in ranges], [0, 12_582_910, 25_165_820, 37_748_730])

    def test_percent_p0_is_full(self):
        self.assertEqual(get_pattern("agenda_percent")(10 * MB, {"p": 0}), [(0, 10 * MB)])

    def test_skipstep(self):                      # step 암호화, skip 건너뜀
        f = get_pattern("agenda_skipstep")
        self.assertEqual(f(100, {"step": 10, "skip": 20}), [(0, 10), (30, 40), (60, 70), (90, 100)])
        with self.assertRaises(ValueError):
            f(100, {"step": 0, "skip": 0})


# ---------------------------------------------------------------- B. Rhysida (arXiv 식 1, 2)
class TestRhysida(unittest.TestCase):
    f = staticmethod(get_pattern("rhysida_chunk"))

    def test_under_1mib_full(self):
        self.assertEqual(self.f(MB - 1), [(0, MB - 1)])

    def test_1_to_2mib_head(self):
        self.assertEqual(self.f(MB + MB // 2), [(0, MB)])

    def test_2_5mib_two_parts(self):              # div=2, 조각 1,310,720
        self.assertEqual(self.f(2 * MB + MB // 2), [(0, MB), (1_310_720, 1_310_720 + MB)])

    def test_just_under_4mib_three_parts(self):   # div=3
        size = 4 * MB - 1
        part = size // 3
        self.assertEqual(self.f(size), [(0, MB), (part, part + MB), (2 * part, 2 * part + MB)])

    def test_exactly_4mib_is_whole(self):         # div=4, 조각 1MiB 4개가 맞닿아 전체
        self.assertEqual(self.f(4 * MB), [(0, 4 * MB)])

    def test_10mib_four_parts(self):
        part = 10 * MB // 4
        self.assertEqual(self.f(10 * MB), [(part * i, part * i + MB) for i in range(4)])


# ---------------------------------------------------------------- Akira
class TestAkira(unittest.TestCase):

    def test_part_half(self):                     # Trellix 의 샘플 843 B: 앞 절반 (843 * 50 // 100 = 421)
        self.assertEqual(get_pattern("akira_auto")(843), [(0, 421)])

    def test_limit_boundary(self):                # 2,000,000 B 이하는 앞부분, 1 B 라도 넘으면 분산
        self.assertEqual(get_pattern("akira_auto")(2_000_000), [(0, 1_000_000)])
        self.assertEqual(len(get_pattern("akira_auto")(2_000_001)), 4)

    def test_spot_percent_50(self):               # 10,000,000 B: chunk = 5,000,000 // 5, step = (10,000,000 - 4,000,000) // 5
        self.assertEqual(get_pattern("akira_spot")(10_000_000),
                         [(0, 1_000_000), (2_200_000, 3_200_000), (4_400_000, 5_400_000), (6_600_000, 7_600_000)])

    def test_spot_total_is_40_percent(self):      # -n 50 인 큰 파일은 파일의 10% 짜리 구간 4개
        self.assertEqual(encrypted_bytes(get_pattern("akira_spot")(10_000_000)), 4_000_000)

    def test_spot_percent_under_50(self):         # -n 30, 9,000,000 B: n = 3, 구간 2개, chunk 900,000, step 2,400,000
        self.assertEqual(get_pattern("akira_spot")(9_000_000, {"percent": 30}), [(0, 900_000), (3_300_000, 4_200_000)])

    def test_full(self):
        self.assertEqual(get_pattern("akira_full")(1234), [(0, 1234)])


# ---------------------------------------------------------------- Play
class TestPlay(unittest.TestCase):

    def test_alternate(self):                     # 3.5 MiB: [0, 1MiB) [2MiB, 3MiB)
        self.assertEqual(get_pattern("play_alternate")(3 * MB + MB // 2), [(0, MB), (2 * MB, 3 * MB)])

    def test_alternate_small_is_full(self):       # 1 MiB 미만은 첫 청크가 파일 전체
        self.assertEqual(get_pattern("play_alternate")(500), [(0, 500)])

    def test_firstlast_large(self):               # 0x500000 초과: 첫 청크와 마지막 청크 (청크 경계 기준)
        size = 6 * MB + 100
        self.assertEqual(get_pattern("play_firstlast")(size), [(0, MB), (6 * MB, size)])

    def test_firstlast_exact_multiple(self):      # 8 MiB: 마지막 청크는 [7MiB, 8MiB)
        self.assertEqual(get_pattern("play_firstlast")(8 * MB), [(0, MB), (7 * MB, 8 * MB)])

    def test_firstlast_up_to_limit_is_full(self): # 0x500000 이하는 전체
        self.assertEqual(get_pattern("play_firstlast")(0x500000), [(0, 0x500000)])
        self.assertEqual(get_pattern("play_firstlast")(3 * MB), [(0, 3 * MB)])


# ---------------------------------------------------------------- 앞부분만 암호화하는 패밀리
class TestHeadFamilies(unittest.TestCase):

    def test_hyflock(self):                       # 큰 파일은 앞 4,096 B
        self.assertEqual(get_pattern("hyflock_prefix")(100_000), [(0, 4096)])

    def test_hyflock_small_is_full(self):         # small_limit(가정 4,096 B) 이하는 전체
        self.assertEqual(get_pattern("hyflock_prefix")(3000), [(0, 3000)])
        self.assertEqual(get_pattern("hyflock_prefix")(50_000, {"small_limit": 60_000}), [(0, 50_000)])

    def test_darkside_fast(self):                 # 첫 블록 0x80000 B (512 KB)
        self.assertEqual(get_pattern("darkside_fast")(1_000_000), [(0, 524_288)])
        self.assertEqual(get_pattern("darkside_fast")(300_000), [(0, 300_000)])

    def test_darkside_full(self):
        self.assertEqual(get_pattern("darkside_full")(1_000_000), [(0, 1_000_000)])

    def test_blackmatter(self):                   # 1 MiB 보다 크면 첫 1 MiB, 작으면 전체 (Tesorion)
        self.assertEqual(get_pattern("blackmatter_head")(5_000_000), [(0, 1_048_576)])
        self.assertEqual(get_pattern("blackmatter_head")(700_000), [(0, 700_000)])

    def test_lockbit2(self):                      # 첫 0x1000 B
        self.assertEqual(get_pattern("lockbit_head")(100_000), [(0, 4096)])

    def test_footer_sizes(self):                  # 푸터 길이는 판별 쪽이 쓰는 값이라 고정해 둔다
        sizes = {name: module_of(name).FOOTER_SIZE for name in ("hyflock_prefix", "darkside_fast", "blackmatter_head", "lockbit_head")}
        self.assertEqual(sizes, {"hyflock_prefix": 556, "darkside_fast": 144, "blackmatter_head": 132, "lockbit_head": 512})


if __name__ == "__main__":
    unittest.main(verbosity=2)
