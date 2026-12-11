"""
test_detector.py — 판정 모듈(M2) 테스트

 A. 경계값: 손으로 만든 엔트리로 classify / safe_length 가 규칙대로 나오는지 (파일 없이 실행됨)
 B. 정답 대조: dataset 의 피해 문서 전부를 판정해서 정답과 비교
      정답 = 원본의 목차(중앙 디렉터리)에 적힌 실제 위치 + 라벨의 실제 암호화 구간
      판정 = 피해 문서만 보고 detector.judge 가 낸 결과
 C. 감염되지 않은 정상 파일: 푸터 없음으로 보고, 모든 엔트리가 정상 + CRC 일치

실행:  python tests/test_detector.py
"""
import io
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
from hwpx_core import BLOCK, find_entries, inflate_prefix, overlaps, read_directory     # noqa: E402
from detector import (classify, judge, judge_headerless, safe_length, trusted_directory,  # noqa: E402
                      NORMAL, PARTIAL, ENCRYPTED, UNKNOWN)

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


# ---------------------------------------------------------------- B-1. 목차(중앙 디렉터리)
def small_zip():
    """엔트리 세 개짜리 ZIP 바이트: 무압축 하나, deflate 둘"""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(zipfile.ZipInfo("mimetype"), "application/hwp+zip", zipfile.ZIP_STORED)
        archive.writestr("Contents/section0.xml", ("<a>" + "가나다라마바사 " * 400 + "</a>").encode("utf-8"), zipfile.ZIP_DEFLATED)
        archive.writestr("Contents/header.xml", b"<h>" + bytes(range(256)) * 8 + b"</h>", zipfile.ZIP_DEFLATED)
    return buffer.getvalue()


def scramble(data, ranges):
    """구간을 암호문처럼 보이는 바이트로 바꾼다"""
    out = bytearray(data)
    for start, end in ranges:
        out[start:end] = bytes((b * 131 + 89) % 251 ^ 0xA5 for b in range(end - start))
    return bytes(out)


class TestDirectory(unittest.TestCase):

    def setUp(self):
        self.clean = small_zip()
        with zipfile.ZipFile(io.BytesIO(self.clean)) as archive:
            self.infos = {i.filename: i for i in archive.infolist()}
            self.start_dir = archive.start_dir
        self.section = self.infos["Contents/section0.xml"]
        self.section_data = self.section.header_offset + 30 + len("Contents/section0.xml")

    def headerless(self, ranges, known=True, data=None):
        """section0 의 헤더를 못 찾은 것으로 보고 목차로 판정"""
        data = scramble(self.clean, ranges) if data is None else data
        directory = read_directory(data + b"F" * 300)
        listed = next(e for e in directory["entries"] if e["name"] == "Contents/section0.xml")
        return judge_headerless(data, listed, ranges, known), data

    def test_read_directory(self):
        for tail in (b"", b"F" * 528, b"PK\x05\x06" + b"\x00" * 40):     # 푸터가 없을 때, 있을 때, 푸터에 가짜 표시가 있을 때
            directory = read_directory(self.clean + tail)
            self.assertEqual([e["name"] for e in directory["entries"]], list(self.infos))
            self.assertEqual((directory["start"], directory["end"]), (self.start_dir, len(self.clean)))
            for entry in directory["entries"]:
                info = self.infos[entry["name"]]
                self.assertEqual((entry["header_offset"], entry["compressed_size"], entry["original_size"], entry["crc32"]),
                                 (info.header_offset, info.compress_size, info.file_size, info.CRC))
                # 데이터 시작 = 다음 헤더 위치 - 압축 크기
                self.assertEqual(entry["next_offset"] - entry["compressed_size"], info.header_offset + 30 + len(info.filename))

    def test_damaged_directory_is_rejected(self):
        self.assertIsNone(read_directory(b""))
        self.assertIsNone(read_directory(b"no zip here" * 100))
        self.assertIsNone(read_directory(scramble(self.clean, [(self.start_dir + 10, self.start_dir + 30)])))   # 목차 안이 깨짐
        self.assertIsNone(read_directory(scramble(self.clean, [(len(self.clean) - 10, len(self.clean))])))      # 목차 끝 표시가 깨짐
        self.assertIsNone(read_directory(self.clean[:self.start_dir] + self.clean[self.start_dir + 1:]))        # 길이가 안 맞음

    def test_headerless_normal(self):
        """헤더만 암호화되고 데이터는 통째로 평문 → 정상 (CRC 로 확인)"""
        entry, data = self.headerless([(self.section.header_offset, self.section.header_offset + 12)])
        self.assertEqual((entry["state"], entry["crc_ok"], entry["data_offset"]), (NORMAL, True, self.section_data))
        self.assertEqual(entry["safe_length"], self.section.compress_size)
        self.assertNotIn("Contents/section0.xml", [e["name"] for e in find_entries(data)])       # 헤더로는 못 찾는다

    def test_headerless_partial(self):
        """헤더 앞쪽과 데이터 뒤쪽이 암호화 → 부분손상. 데이터 바로 앞의 이름 끝으로 위치를 확인한다"""
        ranges = [(self.section.header_offset, self.section.header_offset + 12), (self.section_data + 40, self.section_data + 60)]
        entry, data = self.headerless(ranges)
        self.assertEqual((entry["state"], entry["safe_length"]), (PARTIAL, 40))
        piece = inflate_prefix(data[entry["data_offset"]:entry["data_offset"] + 40])[0]
        with zipfile.ZipFile(io.BytesIO(self.clean)) as archive:
            self.assertTrue(archive.read("Contents/section0.xml").startswith(piece))
            self.assertGreater(len(piece), 0)

    def test_headerless_partial_needs_position_proof(self):
        """헤더가 통째로 암호화되면 위치를 확인할 평문이 없다 → 앞부분을 쓰지 않는다"""
        ranges = [(self.section.header_offset, self.section_data), (self.section_data + 40, self.section_data + 60)]
        self.assertEqual(self.headerless(ranges)[0]["state"], UNKNOWN)

    def test_headerless_encrypted(self):
        entry, _ = self.headerless([(self.section.header_offset, self.section_data + 1)])
        self.assertEqual((entry["state"], entry["safe_length"]), (ENCRYPTED, 0))

    def test_headerless_crc_mismatch(self):
        """구간 밖인데 내용이 다르면(구간을 잘못 안 경우) 쓰지 않는다"""
        broken = scramble(self.clean, [(self.section_data + 5, self.section_data + 9)])
        entry, _ = self.headerless([(self.section.header_offset, self.section.header_offset + 12)], data=broken)
        self.assertEqual((entry["state"], entry["crc_ok"]), (UNKNOWN, False))

    def test_headerless_unknown_ranges(self):
        """암호화 구간을 모를 때는 CRC 가 맞는 것만 정상"""
        ranges = [(self.section.header_offset, self.section.header_offset + 12)]
        self.assertEqual(self.headerless(ranges, known=False)[0]["state"], NORMAL)
        broken = scramble(self.clean, ranges + [(self.section_data + 5, self.section_data + 9)])
        self.assertEqual(self.headerless(ranges, known=False, data=broken)[0]["state"], UNKNOWN)

    def test_directory_not_trusted(self):
        ranges = [(self.section.header_offset, self.section.header_offset + 12)]
        data = scramble(self.clean, ranges)
        found = find_entries(data)
        self.assertIsNotNone(trusted_directory(data, found, ranges))
        self.assertIsNone(trusted_directory(data, found, ranges + [(self.start_dir + 5, self.start_dir + 6)]))   # 목차가 암호화 구간과 겹침
        fake = dict(found[0], header_offset=found[0]["header_offset"] + 1)
        self.assertIsNone(trusted_directory(data, [fake], ranges))                                           # 헤더로 찾은 것이 목차에 없음


class TestDirectoryAgainstTruth(unittest.TestCase):

    def test_all_families(self):
        """목차를 읽은 피해 문서: 엔트리 수가 원본과 같고, 목차로만 아는 엔트리 = 원본에서 헤더가 암호화된 엔트리"""
        folders = [f for f in sorted((ROOT / "dataset").glob("sim_*")) if any(f.glob("*.hwpx"))]
        if not folders:
            self.skipTest("피해 문서가 없음: 먼저 simulator.py 를 실행")
        problems, read, total, headerless, recovered = [], 0, 0, 0, 0
        for folder in folders:
            for victim_path in sorted(folder.glob("*.hwpx")):
                total += 1
                label = json.loads((folder / "labels" / f"{victim_path.stem}.json").read_text(encoding="utf-8"))
                victim = victim_path.read_bytes()
                result = judge(victim)
                if result["directory"] is None:
                    if result["headerless"]:
                        problems.append(f"{victim_path.name}: 목차가 없는데 headerless 가 있음")
                    continue
                read += 1
                ranges = [tuple(r) for r in label["encrypted_ranges"]]
                original_path = ORIGINALS / label["original_file"]
                truth = truth_of(original_path, ranges)
                if result["directory"]["total"] != len(truth):
                    problems.append(f"{victim_path.name}: 목차 엔트리 수 {result['directory']['total']}, 원본 {len(truth)}")
                names = {e["name"] for e in result["headerless"]}
                headerless += len(names)
                if result["footer"]["ranges"] is not None and names != {n for n, (state, _) in truth.items() if state == UNFOUND}:
                    problems.append(f"{victim_path.name}: 목차로만 아는 엔트리가 정답과 다름")
                with zipfile.ZipFile(original_path) as archive:
                    for entry in result["headerless"]:
                        if entry["state"] not in (NORMAL, PARTIAL):
                            continue
                        recovered += 1
                        start = entry["data_offset"]
                        piece = victim[start:start + entry["safe_length"]]
                        if entry["method"] == 8:
                            piece = inflate_prefix(piece)[0]
                        if not archive.read(entry["name"]).startswith(piece):
                            problems.append(f"{victim_path.name} / {entry['name']}: 목차로 건진 내용이 원본과 다름")
        print(f"\n  피해 문서 {total}개 중 목차를 읽은 문서 {read}개, 목차로만 아는 엔트리 {headerless}개 (그중 건진 것 {recovered}개)")
        for line in problems[:30]:
            print("  [문제]", line)
        self.assertEqual(len(problems), 0)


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