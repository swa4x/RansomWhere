"""
test_footer.py — 푸터 읽기와 변종 간격 추정 테스트

 A. 표 값대로 암호화된 문서: 추정을 돌리지 않고 푸터 값을 그대로 쓰는지
 A2. 규칙 점검: 실제 간격의 점수는 항상 (모순 0, 설명 안 됨 0) 이어야 한다
     (하나라도 0 이 아니면 추정 규칙 중에 실제 문서에서 성립하지 않는 것이 있다는 뜻)
 B. 변종 측정: 원본 몇 개를 여러 조건으로 감염시켜 간격을 맞히는 비율을 잰다
      B-1  다른 간격으로 암호화, 푸터에도 그 값   (푸터가 맞는 변종)   → 푸터 값을 유지해야 함
      B-2  표 값대로 암호화, 푸터에는 엉뚱한 값   (푸터가 틀린 경우)   → 표 값으로 바로잡아야 함
      B-3  다른 간격으로 암호화, 푸터에는 엉뚱한 값                    → 실제 간격을 찾아야 함
    B 는 '측정'이다. 증거가 부족한 문서에서는 틀릴 수 있으므로 비율만 출력하고 실패로 치지 않는다.
    결과는 세 가지로 나눈다.
      정확         추정한 암호화 구간이 실제와 같음
      안전한 오답  실제 구간을 모두 포함하지만 더 넓게 잡음 (복구량은 줄지만 암호문을 본문으로 내지는 않음)
      위험한 오답  실제로 암호화된 구간을 놓침 (암호문이 복구 결과에 섞일 수 있음)

실행:  python tests/test_footer.py
"""
import struct
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for folder in ("common", "m1_simulator"):
    sys.path.insert(0, str(ROOT / "modules" / folder))
import simulator                                               # noqa: E402
from footer import (FOOTER_SIZE, collect_evidence, locate,     # noqa: E402
                    read_footer, score)
from hwpx_core import encrypted_ranges, interval_for           # noqa: E402

ORIGINALS = ROOT / "dataset" / "originals"
PER_GROUP = 10            # 크기 구간마다 원본 몇 개로 잴지


def infect_with(original, interval):
    """시뮬레이터의 간격표를 잠깐 바꿔서 원하는 간격으로 감염시킨다."""
    keep = simulator.interval_for
    simulator.interval_for = lambda size: interval
    try:
        victim, _ = simulator.infect(original, simulator.BASE_SEED)
    finally:
        simulator.interval_for = keep
    return victim


def forge_interval(victim, value):
    """푸터의 간격 필드만 다른 값으로 바꾼다."""
    forged = bytearray(victim)
    struct.pack_into("<Q", forged, len(forged) - FOOTER_SIZE + 16, value)
    return bytes(forged)


def pick_originals():
    small, large = [], []
    for path in sorted(ORIGINALS.glob("*.hwpx")):
        size = path.stat().st_size
        if 8 * 1024 <= size < 1024 * 1024 and len(small) < PER_GROUP:
            small.append(path)
        elif 1024 * 1024 <= size < 20 * 1024 * 1024 and len(large) < PER_GROUP:
            large.append(path)
    return small, large


class TestFooter(unittest.TestCase):

    def test_no_footer(self):
        self.assertIsNone(read_footer(b"PK\x03\x04" + b"\x00" * 1000))
        self.assertIsNone(locate(b""))

    def test_table_interval_is_trusted(self):
        """A. 표 값대로 암호화된 문서는 추정 없이 푸터 값을 쓴다"""
        small, large = pick_originals()
        if not small and not large:
            self.skipTest("원본이 없음")
        for path in (small + large)[:6]:
            original = path.read_bytes()
            victim, _ = simulator.infect(original, simulator.BASE_SEED)
            info = locate(victim)
            self.assertEqual(info["interval"], interval_for(len(original)), path.name)
            self.assertEqual(info["interval_source"], "footer", path.name)
            self.assertIsNone(info["estimation"], path.name)

    def test_true_interval_scores_zero(self):
        """A2. 실제 간격은 어떤 규칙에도 걸리지 않아야 한다"""
        small, large = pick_originals()
        if not small and not large:
            self.skipTest("원본이 없음")
        problems = []
        checked = 0
        for paths, variant in ((small, 8), (large, 64)):
            for path in paths:
                original = path.read_bytes()
                for real in (interval_for(len(original)), variant):
                    victim = infect_with(original, real)
                    evidence = collect_evidence(victim, len(original))
                    result = tuple(score(evidence, len(original), real))
                    checked += 1
                    if result != (0, 0):
                        problems.append(f"{path.name[:40]} 실제 I={real}: 모순 {result[0]}, 설명 안 됨 {result[1]}")
        print(f"\n  실제 간격 {checked}건 점검, 0 점이 아닌 것 {len(problems)}건")
        for line in problems[:10]:
            print("  [문제]", line)
        self.assertEqual(problems, [])

    def test_variant_measurement(self):
        """B. 변종 측정 (비율만 출력)"""
        small, large = pick_originals()
        if not small and not large:
            self.skipTest("원본이 없음")
        # (이름, 원본 목록, 실제 간격, 푸터에 적을 간격)   None = 표 값
        cases = [
            ("B-1 작은 문서: 실제 8,   푸터 8  ", small, 8, 8),
            ("B-1 큰 문서:   실제 64,  푸터 64 ", large, 64, 64),
            ("B-2 작은 문서: 실제 4,   푸터 512", small, None, 512),
            ("B-2 큰 문서:   실제 512, 푸터 4  ", large, None, 4),
            ("B-3 작은 문서: 실제 8,   푸터 512", small, 8, 512),
            ("B-3 큰 문서:   실제 64,  푸터 4  ", large, 64, 4),
        ]
        print()
        for name, paths, real, written in cases:
            exact, safe, danger = 0, 0, []
            for path in paths:
                original = path.read_bytes()
                actual = real if real is not None else interval_for(len(original))
                victim = forge_interval(infect_with(original, actual), written)
                info = locate(victim)
                truth = set(encrypted_ranges(len(original), actual))
                guessed = set(info["ranges"])
                if guessed == truth:
                    exact += 1
                elif truth <= guessed:
                    safe += 1
                else:
                    danger.append(f"{path.name[:30]} → {info['interval']}")
            print(f"  {name}: 정확 {exact}, 안전한 오답 {safe}, 위험한 오답 {len(danger)}  (문서 {len(paths)}개)"
                  + (f"   위험: {'; '.join(danger[:3])}" if danger else ""))


if __name__ == "__main__":
    unittest.main(verbosity=2)