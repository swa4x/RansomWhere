"""
test_identify.py — 패밀리 판별 테스트

 A. 푸터 모양: 손으로 만든 푸터를 붙인 파일이 그 패밀리로 판별되는지 (dataset 없이 실행됨)
      푸터는 이 파일 안에서 조사 문서의 배치대로 직접 만든다 (시뮬레이터 코드를 쓰지 않는다)
 B. 정답 대조: dataset/sim_* 의 피해 문서 전부를 판별해서 라벨과 비교
      푸터로 확인되는 패밀리(Medusa, Royal, Rhysida, BlackCat, Akira, Play)는 전부 맞아야 한다
      어느 패밀리든 실제 암호화 구간을 놓치면(위험) 실패
      푸터에 표시가 없는 Agenda, LockBit 2.0, DarkSide, BlackMatter 는 '측정'이다.
      증거가 없는 문서는 '미상'이 되므로 비율만 출력한다
 C. 감염되지 않은 원본은 어떤 패밀리로도 판별되지 않아야 한다
 D. 판정 대조: 구간을 정한 모든 피해 문서에서, 엔트리 상태가 정답(원본 목차 + 라벨의 실제 구간)과 같아야 한다
      test_detector.py 의 B 를 Medusa 가 아닌 패밀리까지 넓힌 것

실행:  python tests/test_identify.py
"""
import hashlib
import io
import json
import struct
import sys
import unittest
import zipfile
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for folder in ("common", "m4_evaluation"):
    sys.path.insert(0, str(ROOT / "modules" / folder))
sys.path.insert(0, str(ROOT / "modules" / "m2_detector"))
from identify import identify                                  # noqa: E402
from detector import classify, judge, NORMAL, PARTIAL          # noqa: E402
from hwpx_core import inflate_prefix                           # noqa: E402
from evaluate import compare_ranges                            # noqa: E402

ORIGINALS = ROOT / "dataset" / "originals"
MIB = 1024 * 1024
CONFIRMED = ("medusa", "royal", "rhysida", "blackcat", "akira", "play", "hyflock")   # 푸터 모양으로 확인되는 패밀리


def noise(tag, length):
    return hashlib.shake_256(tag.encode()).digest(length)


def small_zip(extra=0):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("mimetype", "application/hwp+zip")
        archive.writestr("Contents/section0.xml", "<a>" + "본문 " * 2000 + "</a>")
        if extra:
            archive.writestr(zipfile.ZipInfo("BinData/image1.png"), noise("image", extra), zipfile.ZIP_STORED)
    return buffer.getvalue()


def scramble(data, ranges):
    """구간을 무작위 바이트로 바꾼다 (암호문 흉내)"""
    out = bytearray(data)
    for start, end in ranges:
        out[start:end] = noise(f"{start}", end - start)
    return bytes(out)


# ---------------------------------------------------------------- A. 푸터 모양
class TestFooterShapes(unittest.TestCase):

    def test_clean_zip_is_not_infected(self):
        self.assertIsNone(identify(small_zip()))

    def test_rhysida(self):                       # 키 0x200 + 길이 4 + IV 0x200 + 길이 4 + 버전 4(값 1) = 0x40C
        body = small_zip()
        footer = noise("k", 0x200) + struct.pack("<I", 0x200) + noise("v", 0x200) + struct.pack("<II", 0x200, 1)
        self.assertEqual(len(footer), 0x40C)
        info = identify(scramble(body, [(0, len(body))]) + footer)
        self.assertEqual(info["family"], "rhysida")
        self.assertEqual(info["original_size"], len(body))
        self.assertTrue(info["full"])             # 1MiB 미만은 전체 암호화

    def test_rhysida_2_5mib_ranges(self):         # 2.5MiB: 0 과 크기/2 에서 1MiB 씩
        body = small_zip(extra=2 * MIB + MIB // 2)
        footer = noise("k", 0x200) + struct.pack("<I", 0x200) + noise("v", 0x200) + struct.pack("<II", 0x200, 1)
        half = len(body) // 2
        info = identify(scramble(body, [(0, MIB), (half, half + MIB)]) + footer)
        self.assertEqual(info["ranges"], [(0, MIB), (half, half + MIB)])
        self.assertFalse(info["full"])

    def test_royal_original_size_field(self):     # 크기 칸 = 원본 크기 (소만사, Trellix)
        body = small_zip()
        padded = body + bytes(-len(body) % 16)
        victim = scramble(padded, [(0, len(padded))]) + noise("r", 512) + struct.pack("<QQ", len(body), 100)
        info = identify(victim)
        self.assertEqual((info["family"], info["original_size"], info["content_end"]), ("royal", len(body), len(padded)))
        self.assertTrue(info["full"])

    def test_royal_rounded_size_field(self):      # 크기 칸 = 16 의 배수로 올린 크기 (Cybereason, Trend Micro)
        body = small_zip()
        padded = body + bytes(-len(body) % 16)
        victim = scramble(padded, [(0, len(padded))]) + noise("r", 512) + struct.pack("<QQ", len(padded), 100)
        self.assertEqual(identify(victim)["family"], "royal")

    def test_royal_ep_50_ranges(self):            # 10,000,000 B, -ep 50 → 500,000 암호화, 500,000 건너뜀, 10번
        size = 10_000_000
        body = small_zip(extra=size - len(small_zip()) - 100)
        body = body + bytes(-len(body) % 16)
        ranges = [(k * (len(body) // 100 * 10 // 16 * 16), 0) for k in range(10)]   # 아래에서 판별 결과와 개수만 비교
        info = identify(body + noise("r", 512) + struct.pack("<QQ", len(body), 50))
        self.assertEqual((info["family"], info["params"]), ("royal", {"percent": 50}))
        self.assertEqual(len(info["ranges"]), len(ranges))
        self.assertEqual(info["ranges"][0][0], 0)
        self.assertFalse(info["full"])

    def test_royal_bad_percent_rejected(self):    # -ep 칸이 1~100 이 아니면 Royal 이 아님
        body = small_zip()
        padded = body + bytes(-len(body) % 16)
        victim = scramble(padded, [(0, len(padded))]) + noise("r", 512) + struct.pack("<QQ", len(body), 101)
        self.assertNotEqual(identify(victim)["family"], "royal")

    def test_blackcat(self):                      # 표식 4 + RSA 256 + 00 00 01 00 + 같은 표식 4 = 268
        body = small_zip()
        marker = bytes.fromhex("1947B2CE")
        footer = marker + noise("b", 256) + bytes.fromhex("00000100") + marker
        self.assertEqual(len(footer), 268)
        info = identify(scramble(body, [(0, len(body))]) + footer)
        self.assertEqual((info["family"], info["original_size"], info["confidence"]), ("blackcat", len(body), "추정"))
        self.assertTrue(info["full"])             # 10MB 이하는 어느 후보로도 전체 암호화

    def test_blackcat_marker_must_match(self):
        body = small_zip()
        footer = bytes.fromhex("1947B2CE") + noise("b", 256) + bytes.fromhex("00000100") + bytes.fromhex("1947B301")
        self.assertNotEqual(identify(scramble(body, [(0, len(body))]) + footer)["family"], "blackcat")

    def test_akira_part(self):                    # RSA 512 + 0 열두 개 + 모드 1 + 비율 50 + 원본 크기 8 = 534
        body = small_zip()
        half = len(body) * 50 // 100
        footer = noise("ak", 512) + bytes(12) + bytes([1, 50]) + struct.pack("<Q", len(body))
        self.assertEqual(len(footer), 534)
        info = identify(scramble(body, [(0, half)]) + footer)
        self.assertEqual((info["family"], info["confidence"], info["original_size"]), ("akira", "확정", len(body)))
        self.assertEqual(info["ranges"], [(0, half)])

    def test_akira_spot(self):                    # 모드 2, 비율 50: 파일의 10% 짜리 구간 4개
        size = 3_000_000
        body = small_zip(extra=size - len(small_zip(extra=1)) + 1)
        footer = noise("ak", 512) + bytes(12) + bytes([2, 50]) + struct.pack("<Q", size)
        info = identify(body + footer)
        self.assertEqual(info["family"], "akira")
        self.assertEqual(info["ranges"], [(0, 300_000), (660_000, 960_000), (1_320_000, 1_620_000), (1_980_000, 2_280_000)])

    def test_akira_wrong_size_rejected(self):     # 원본 크기 칸이 '파일 크기 - 534' 와 다르면 Akira 가 아님
        body = small_zip()
        footer = noise("ak", 512) + bytes(12) + bytes([1, 50]) + struct.pack("<Q", len(body) + 1)
        self.assertNotEqual(identify(scramble(body, [(0, len(body))]) + footer)["family"], "akira")

    PLAY_HEAD = bytes(range(16))                  # 이 16 B 의 xxHash32 는 0xB72837F4

    def play_footer(self, tail=0xB72837F4):       # 표식 16 + 칸 4개 + 청크 크기 + 표식 해시 + 청크 수 + 키 1024 = 0x428
        footer = (self.PLAY_HEAD + struct.pack("<HHHH", 0, 0, 0, 0) + struct.pack("<II", 0x100000, tail)
                  + struct.pack("<Q", 1) + noise("pk", 1024))
        self.assertEqual(len(footer), 0x428)
        return footer

    def test_play(self):
        body = small_zip()
        info = identify(scramble(body, [(0, len(body))]) + self.play_footer())
        self.assertEqual((info["family"], info["original_size"], info["confidence"]), ("play", len(body), "추정"))
        self.assertTrue(info["full"])             # 1 MiB 미만은 어느 규칙으로도 전체 암호화
        self.assertNotIn("표식 해시", info["note"])

    def three_part_zip(self):                     # 이미지 1.1 MiB, 작은 XML, 이미지 1.3 MiB → XML 이 [1MiB, 2MiB) 안에 놓인다
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr(zipfile.ZipInfo("BinData/image1.png"), noise("a", MIB + MIB // 10), zipfile.ZIP_STORED)
            archive.writestr("Contents/section0.xml", "<a>" + "본문 " * 2000 + "</a>")
            archive.writestr(zipfile.ZipInfo("BinData/image2.png"), noise("b", MIB + 3 * MIB // 10), zipfile.ZIP_STORED)
        return buffer.getvalue()

    def test_play_alternate_chosen_by_evidence(self):   # 약 2.4 MiB: [0, 1MiB) 와 [2MiB, 끝) 이 암호화되고 가운데 XML 이 온전함
        body = self.three_part_zip()
        info = identify(scramble(body, [(0, MIB), (2 * MIB, len(body))]) + self.play_footer())
        self.assertEqual((info["family"], info["pattern"], info["tied"]), ("play", "play_alternate", []))
        self.assertEqual(info["ranges"], [(0, MIB), (2 * MIB, len(body))])

    def test_play_tie_uses_union(self):           # 같은 크기가 전체 암호화되면 증거가 없다 → 두 후보를 합친 구간(전체)을 쓴다
        body = self.three_part_zip()
        info = identify(scramble(body, [(0, len(body))]) + self.play_footer())
        self.assertEqual(info["family"], "play")
        self.assertEqual(len(info["tied"]), 1)
        self.assertTrue(info["full"])

    def test_play_marker_hash_mismatch_noted(self):
        body = small_zip()
        info = identify(scramble(body, [(0, len(body))]) + self.play_footer(tail=0x12345678))
        self.assertEqual(info["family"], "play")
        self.assertIn("표식 해시", info["note"])

    def test_xxhash32_known_values(self):         # 공개된 xxHash32 값 (seed 0)
        from identify import xxhash32
        self.assertEqual(xxhash32(b""), 0x02CC5D05)
        self.assertEqual(xxhash32(b"abc"), 0x32D153FF)
        self.assertEqual(xxhash32(b"Nobody inspects the spammish repetition"), 0xE2293B2F)

    def test_agenda_2026_mark(self):              # 끝 30 B 문자열. 구간 규칙은 확인하지 못해 계산하지 않음
        body = small_zip()
        info = identify(scramble(body, [(0, len(body))]) + noise("a", 520) + b"-----END CIPHERTEXT BLOCK-----")
        self.assertEqual((info["family"], info["variant"]), ("agenda", "2026"))
        self.assertIsNone(info["ranges"])

    def test_agenda_2022_n1p1(self):              # 2,110,000 B: 앞 2MiB 암호화, 건너뛰는 양 21,100 B 안에서 파일이 끝남
        size = 2_110_000
        body = small_zip(extra=size - len(small_zip(extra=1)) + 1)
        self.assertEqual(len(body), size)
        info = identify(scramble(body, [(0, 2 * MIB)]) + noise("a", 512))
        self.assertEqual((info["family"], info["variant"], info["confidence"]), ("agenda", "2022", "추정"))
        self.assertEqual((info["original_size"], info["ranges"]), (size, [(0, 2 * MIB)]))

    def test_512_tail_unknown_setting(self):      # 512 B 꼬리는 맞지만 남은 엔트리가 없어 설정을 확인할 수 없음 → 구간을 정하지 않음
        body = small_zip(extra=3 * MIB)
        info = identify(scramble(body, [(0, MIB)]) + noise("a", 512))
        self.assertEqual((info["family"], info["ranges"], info["footer_size"]), ("unknown", None, 512))

    def many_entries_zip(self, count=40, each=40_000):   # 작은 이미지 여러 개: 어느 구간 뒤에도 온전한 엔트리가 남는다
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("mimetype", "application/hwp+zip")
            for i in range(count):
                archive.writestr(zipfile.ZipInfo(f"BinData/image{i}.png"), noise(f"img{i}", each), zipfile.ZIP_STORED)
            archive.writestr("Contents/section0.xml", "<a>" + "본문 " * 2000 + "</a>")
        return buffer.getvalue()

    def test_hyflock(self):                       # 길이 8 + IV 16 + "HFLKEY01" + 실행 ID 12 + RSA 512 = 556
        body = self.many_entries_zip()
        footer = struct.pack("<Q", 4096) + noise("iv", 16) + b"HFLKEY01" + b"run-id-00001" + noise("hk", 512)
        self.assertEqual(len(footer), 556)
        info = identify(scramble(body, [(0, 4096)]) + footer)
        self.assertEqual((info["family"], info["confidence"], info["original_size"]), ("hyflock", "확정", len(body)))
        self.assertEqual(info["ranges"], [(0, 4096)])

    def test_hyflock_big_endian_length(self):     # 길이 칸의 바이트 순서를 몰라 둘 다 받아들인다
        body = self.many_entries_zip()
        footer = struct.pack(">Q", 4096) + noise("iv", 16) + b"HFLKEY01" + b"run-id-00001" + noise("hk", 512)
        self.assertEqual(identify(scramble(body, [(0, 4096)]) + footer)["ranges"], [(0, 4096)])

    def test_lockbit2_vs_agenda(self):            # 둘 다 512 B 꼬리. 앞 4 KB 만 암호화됐으면 LockBit 2.0
        body = self.many_entries_zip()
        info = identify(scramble(body, [(0, 4096)]) + noise("lb", 512))
        self.assertEqual((info["family"], info["variant"], info["confidence"]), ("lockbit", "2.0", "추정"))
        self.assertEqual(info["ranges"], [(0, 4096)])

    def test_darkside(self):                      # 끝 144 B, 앞 0x80000 B
        body = self.many_entries_zip()
        self.assertGreater(len(body), 0x80000)
        info = identify(scramble(body, [(0, 0x80000)]) + noise("ds", 144))
        self.assertEqual((info["family"], info["confidence"], info["original_size"]), ("darkside", "추정", len(body)))
        self.assertEqual(info["ranges"], [(0, 0x80000)])

    def test_blackmatter(self):                   # 끝 132 B, 앞 1 MiB
        body = self.many_entries_zip()
        self.assertGreater(len(body), MIB)
        info = identify(scramble(body, [(0, MIB)]) + noise("bm", 132))
        self.assertEqual((info["family"], info["original_size"]), ("blackmatter", len(body)))
        self.assertEqual(info["ranges"], [(0, MIB)])

    def test_darkside_fully_encrypted_is_unknown(self):   # 전체가 암호화되면 목차 끝이 안 보여 가릴 수 없다
        body = small_zip()
        self.assertEqual(identify(scramble(body, [(0, len(body))]) + noise("ds", 144))["family"], "unknown")

    def test_unknown(self):                       # 아는 푸터도 없고 남은 구조도 없음
        info = identify(noise("x", 100_000))
        self.assertEqual((info["family"], info["ranges"]), ("unknown", None))


# ---------------------------------------------------------------- B. 정답 대조
class TestAgainstLabels(unittest.TestCase):

    def test_whole_dataset(self):
        folders = [f for f in sorted((ROOT / "dataset").glob("sim_*")) if any(f.glob("*.hwpx"))]
        if not folders:
            self.skipTest("피해 문서가 없음: 먼저 simulator.py 를 실행")
        problems = []
        for folder in folders:
            table, ranges = Counter(), Counter()
            for victim_path in sorted(folder.glob("*.hwpx")):
                label = json.loads((folder / "labels" / f"{victim_path.stem}.json").read_text(encoding="utf-8"))
                family = label.get("family", "medusa")
                info = identify(victim_path.read_bytes()) or {"family": "clean", "ranges": None}
                result = compare_ranges(info["ranges"], label["encrypted_ranges"], label["original_size"])
                table[info["family"]] += 1
                ranges[result] += 1
                if result == "위험":
                    problems.append(f"{victim_path.name}: 실제 암호화 구간을 놓침")
                if family in CONFIRMED and info["family"] != family:
                    problems.append(f"{victim_path.name}: 정답 {family}, 판별 {info['family']}")
                if family in ("medusa", "royal", "rhysida", "akira", "hyflock") and result != "일치":
                    problems.append(f"{victim_path.name}: 구간이 라벨과 다름 ({result})")
            print(f"\n  {folder.name}: 판별 " + ", ".join(f"{k} {v}" for k, v in sorted(table.items()))
                  + " / 구간 " + ", ".join(f"{k} {v}" for k, v in sorted(ranges.items())))
        for line in problems[:30]:
            print("  [문제]", line)
        self.assertEqual(len(problems), 0, f"문제 {len(problems)}건 (위 목록 참고)")


# ---------------------------------------------------------------- C. 정상 파일
class TestCleanFiles(unittest.TestCase):

    def test_originals_are_not_infected(self):
        originals = sorted(ORIGINALS.glob("*.hwpx"))
        if not originals:
            self.skipTest("원본이 없음")
        for path in originals:
            self.assertIsNone(identify(path.read_bytes()), path.name)


# ---------------------------------------------------------------- D. 판정 대조
class TestJudgeAllFamilies(unittest.TestCase):

    def test_states_match_truth(self):
        folders = [f for f in sorted((ROOT / "dataset").glob("sim_*")) if any(f.glob("*.hwpx"))]
        if not folders:
            self.skipTest("피해 문서가 없음: 먼저 simulator.py 를 실행")
        problems, checked, prefixes = [], 0, 0
        for folder in folders:
            for victim_path in sorted(folder.glob("*.hwpx")):
                label = json.loads((folder / "labels" / f"{victim_path.stem}.json").read_text(encoding="utf-8"))
                victim = victim_path.read_bytes()
                result = judge(victim)
                if result["footer"] is None or result["footer"]["ranges"] is None:
                    continue                      # 구간을 정하지 못한 문서는 B 에서 '모름'으로 센다
                ranges = [tuple(r) for r in label["encrypted_ranges"]]
                original_path = ORIGINALS / label["original_file"]
                raw = original_path.read_bytes()
                judged = {e["name"]: e for e in result["entries"]}
                with zipfile.ZipFile(original_path) as archive:
                    names = set()
                    for info in archive.infolist():
                        if info.is_dir():
                            continue
                        names.add(info.filename)
                        name_len, extra_len = struct.unpack_from("<HH", raw, info.header_offset + 26)
                        entry = {"header_offset": info.header_offset,
                                 "data_offset": info.header_offset + 30 + name_len + extra_len,
                                 "compressed_size": info.compress_size, "has_descriptor": False}
                        truth = classify(entry, ranges)
                        got = judged[info.filename] if info.filename in judged else None
                        checked += 1
                        if (got["state"] if got else None) != truth:
                            problems.append(f"{victim_path.name} / {info.filename}: 정답 {truth}, 판정 {got and got['state']}")
                        elif truth == NORMAL and got["crc_ok"] is not True:
                            problems.append(f"{victim_path.name} / {info.filename}: 정상인데 CRC 불일치")
                        elif truth == PARTIAL and info.compress_type == zipfile.ZIP_DEFLATED:
                            start = got["data_offset"]
                            piece, _, _ = inflate_prefix(victim[start:start + got["safe_length"]])
                            prefixes += 1
                            if piece != archive.read(info)[:len(piece)]:
                                problems.append(f"{victim_path.name} / {info.filename}: 앞부분이 원본과 다름")
                for name in set(judged) - names:
                    problems.append(f"{victim_path.name} / {name}: 원본에 없는 가짜 엔트리")
        print(f"\n  엔트리 {checked}개 대조, 부분손상 엔트리의 앞부분 {prefixes}개를 원본과 비교")
        for line in problems[:30]:
            print("  [문제]", line)
        self.assertEqual(len(problems), 0, f"문제 {len(problems)}건 (위 목록 참고)")


if __name__ == "__main__":
    unittest.main(verbosity=2)
