"""
test_detector.py — 판정 모듈(M2) 테스트

 A. 경계값: 손으로 만든 엔트리로 classify / safe_length 가 규칙대로 나오는지 (파일 없이 실행됨)
 B. 정답 대조: dataset 의 피해 문서 전부를 판정해서 정답과 비교
      정답 = 원본의 목차(중앙 디렉터리)에 적힌 실제 위치 + 라벨의 실제 암호화 구간
      판정 = 피해 문서만 보고 detector.judge 가 낸 결과
 C. 감염되지 않은 정상 파일: 푸터 없음으로 보고, 모든 엔트리가 정상 + CRC 일치

실행:  python tests/test_detector.py
"""
import json
import struct
import sys
import unittest
import zipfile
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "modules" / "common"))
sys.path.insert(0, str(ROOT / "modules" / "m2_detector"))
from hwpx_core import BLOCK, inflate_prefix, overlaps                     # noqa: E402
from detector import classify, judge, safe_length, NORMAL, PARTIAL, ENCRYPTED, UNKNOWN   # noqa: E402

ORIGINALS = ROOT / "dataset" / "originals"
VICTIMS = ROOT / "dataset" / "sim_medusa_v4"
UNFOUND = "식별불가"


# ---------------------------------------------------------------- A. 경계값
class TestBoundaries(unittest.TestCase):
    """암호화 구간이 [4096, 8192) 하나라고 가정한다."""
    R = [(BLOCK, 2 * BLOCK)]

    @staticmethod
    def entry(header, name_len, size, descriptor=False):
        return {"header_offset": header, "data_offset": header + 30 + name_len,
                "compressed_size": size, "has_descriptor": descriptor}

    def test_normal_before_block(self):
        e = self.entry(1000, 10, BLOCK - 1040)           # 데이터가 4096 바로 앞에서 끝남
        self.assertEqual(classify(e, self.R), NORMAL)
        self.assertEqual(safe_length(e, self.R), BLOCK - 1040)

    def test_partial_one_byte_into_block(self):
        e = self.entry(1000, 10, BLOCK - 1039)           # 데이터가 암호화 구간에 1바이트 들어감
        self.assertEqual(classify(e, self.R), PARTIAL)
        self.assertEqual(safe_length(e, self.R), BLOCK - 1040)

    def test_partial_across_whole_block(self):
        e = self.entry(1000, 10, 3 * BLOCK)
        self.assertEqual(classify(e, self.R), PARTIAL)

    def test_encrypted_data_starts_at_block(self):
        e = self.entry(BLOCK - 40, 10, 100)              # 헤더는 4096 에서 끝나고 데이터가 4096 에서 시작
        self.assertEqual(classify(e, self.R), ENCRYPTED)

    def test_unfound_name_crosses_block(self):
        e = self.entry(BLOCK - 35, 10, 100)              # 이름 끝 5바이트가 암호화 구간 안
        self.assertIsNone(classify(e, self.R))

    def test_unfound_signature_split(self):
        e = self.entry(BLOCK - 2, 10, 100)               # 시그니처 4바이트가 경계에서 갈림
        self.assertIsNone(classify(e, self.R))

    def test_unfound_header_inside_block(self):
        self.assertIsNone(classify(self.entry(BLOCK + 100, 10, 50), self.R))

    def test_normal_right_after_block(self):
        e = self.entry(2 * BLOCK, 10, 500)               # 구간 끝(8192)에서 시작. 끝은 포함하지 않으므로 정상
        self.assertEqual(classify(e, self.R), NORMAL)

    def test_empty_entry(self):
        self.assertEqual(classify(self.entry(BLOCK - 40, 10, 0), self.R), NORMAL)

    def test_descriptor_entry(self):
        self.assertEqual(classify(self.entry(1000, 10, 0, descriptor=True), self.R), UNKNOWN)


# ---------------------------------------------------------------- B. 정답 대조
def truth_of(original_path, ranges):
    """원본의 목차로 계산한 정답: {이름: (상태, 압축 방식)}"""
    raw = original_path.read_bytes()
    truth = {}
    with zipfile.ZipFile(original_path) as archive:
        for info in archive.infolist():
            if info.is_dir():
                continue
            header = info.header_offset
            name_len, extra_len = struct.unpack_from("<HH", raw, header + 26)
            start = header + 30 + name_len + extra_len
            size = info.compress_size
            if overlaps(header, start, ranges):
                state = UNFOUND
            elif size == 0:
                state = NORMAL
            elif overlaps(start, start + 1, ranges):
                state = ENCRYPTED
            elif overlaps(start, start + size, ranges):
                state = PARTIAL
            else:
                state = NORMAL
            truth[info.filename] = (state, info.compress_type)
    return truth


class TestAgainstTruth(unittest.TestCase):

    def test_whole_dataset(self):
        victims = sorted(VICTIMS.glob("*.hwpx"))
        if not victims:
            self.skipTest("피해 문서가 없음: 먼저 simulator.py 를 실행")
        table = Counter()            # (정답, 판정) → 개수
        problems = []
        prefix_checked = 0
        for victim_path in victims:
            label = json.loads((VICTIMS / "labels" / f"{victim_path.stem}.json").read_text(encoding="utf-8"))
            original_path = ORIGINALS / label["original_file"]
            ranges = [tuple(r) for r in label["encrypted_ranges"]]
            truth = truth_of(original_path, ranges)

            victim = victim_path.read_bytes()
            judged = {e["name"]: e for e in judge(victim)["entries"]}

            for name, (state, method) in truth.items():
                got = judged[name]["state"] if name in judged else UNFOUND
                table[(state, got)] += 1
                if got != state:
                    problems.append(f"{victim_path.name} / {name}: 정답 {state}, 판정 {got}")
                elif state == NORMAL and judged[name]["crc_ok"] is not True:
                    problems.append(f"{victim_path.name} / {name}: 정상인데 CRC 불일치")
                elif state == PARTIAL and method == zipfile.ZIP_DEFLATED:
                    # 안전 길이만큼 풀면 원본 내용의 '앞부분'과 정확히 같아야 한다
                    entry = judged[name]
                    start = entry["data_offset"]
                    piece, _, _ = inflate_prefix(victim[start:start + entry["safe_length"]])
                    with zipfile.ZipFile(original_path) as archive:
                        with archive.open(name) as stream:
                            expected = stream.read(len(piece))
                    prefix_checked += 1
                    if piece != expected:
                        problems.append(f"{victim_path.name} / {name}: 앞부분이 원본과 다름")
            for name in set(judged) - set(truth):
                table[("(원본에 없음)", judged[name]["state"])] += 1
                problems.append(f"{victim_path.name} / {name}: 원본에 없는 가짜 엔트리")

        print(f"\n  문서 {len(victims)}개, 엔트리 {sum(table.values())}개 대조")
        for (state, got), count in sorted(table.items()):
            mark = "" if state == got else "   ← 불일치"
            print(f"    정답 {state:<6} → 판정 {got:<6} {count:>6}개{mark}")
        print(f"  부분손상 엔트리의 앞부분을 원본과 비교: {prefix_checked}개")
        for line in problems[:30]:
            print("  [문제]", line)
        self.assertEqual(len(problems), 0, f"문제 {len(problems)}건 (위 목록 참고)")


# ---------------------------------------------------------------- C. 정상 파일
class TestCleanFile(unittest.TestCase):

    def test_originals_are_not_infected(self):
        originals = sorted(ORIGINALS.glob("*.hwpx"))[:10]        # 앞에서 10개만
        if not originals:
            self.skipTest("원본이 없음")
        for path in originals:
            result = judge(path.read_bytes())
            with zipfile.ZipFile(path) as archive:
                expected = sum(1 for info in archive.infolist() if not info.is_dir())
            self.assertFalse(result["infected"], path.name)
            self.assertEqual(len(result["entries"]), expected, f"{path.name}: 엔트리 수가 목차와 다름")
            for e in result["entries"]:
                self.assertEqual(e["state"], NORMAL, f"{path.name} / {e['name']}")
                self.assertTrue(e["crc_ok"], f"{path.name} / {e['name']}: CRC 불일치")


if __name__ == "__main__":
    unittest.main(verbosity=2)