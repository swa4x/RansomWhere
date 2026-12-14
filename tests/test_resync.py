"""
test_resync.py — 압축 스트림을 중간부터 푸는 모듈(common/deflate_resync.py) 테스트

 A. 이어 풀기(continue_block): 블록이 하나인 스트림을 만들어 중간을 가리고, 그 뒤를 앞부분의 표로 이어 푼다
      - 풀기 시작한 곳이 실제 기호 경계인지, 값이 나온 바이트가 원본과 한 바이트도 다르지 않은지
      - 마지막 블록이 아니면(뒤에서 표가 바뀔 수 있으면) 풀지 않는지
      - 앞부분에 블록 머리가 다 들어 있지 않으면, 평문 구간이 너무 짧으면 풀지 않는지
 B. 새 블록(resync): 블록이 여러 개인 스트림에서 새 블록 시작을 찾아 푼다. 암호문처럼 보이는 데이터에서는 아무것도 안 나온다
 C. 작은 함수들: 비트 당기기, 텍스트·XML 확인, 블록 따라가기
 D. 정답 대조: dataset 의 피해 문서에서 만든 조각 전부를 원본과 비교 (값이 나온 바이트는 원본과 같아야 한다)

실행:  python tests/test_resync.py
"""
import json
import random
import struct
import sys
import unittest
import zipfile
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for folder in ("common", "m2_detector", "m3_recovery"):
    sys.path.insert(0, str(ROOT / "modules" / folder))
import deflate_resync as dr                                             # noqa: E402
from extractor import extract, fragment_text, plain_runs               # noqa: E402

ORIGINALS = ROOT / "dataset" / "originals"
WORDS = "보도자료 배포 일시 담당 부서 국민 안전 정책 추진 결과 발표 예정 지원 사업 대상 기간".split()


def make_xml(paragraphs, fresh, seed):
    """section 비슷한 XML. fresh 는 낱말 가운데 처음 나오는 글자로 된 것의 비율"""
    rng = random.Random(seed)
    body = "".join(
        f'<hp:p id="{i}" paraPrIDRef="{i % 7}"><hp:run charPrIDRef="{i % 5}"><hp:t>'
        + " ".join(rng.choice(WORDS) if rng.random() > fresh else "".join(chr(rng.randrange(0xAC00, 0xD7A3)) for _ in range(3))
                   for _ in range(rng.randrange(5, 30)))
        + "</hp:t></hp:run></hp:p>" for i in range(paragraphs))
    return ('<?xml version="1.0"?><hs:sec>' + body + "</hs:sec>").encode("utf-8")


def deflate(data, level=9, mem=9):
    engine = zlib.compressobj(level, zlib.DEFLATED, -15, mem)
    return engine.compress(data) + engine.flush()


def positions_of(compressed):
    """실제 블록·기호 경계 → 그때까지 나온 바이트 수"""
    table = {}
    dr.walk_blocks(compressed, table)
    return table


def wrong_bytes(piece, original, offset):
    return sum(1 for got, real in zip(piece, original[offset:offset + len(piece)]) if got != dr.UNKNOWN and got != real)


class TestContinueBlock(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.xml = make_xml(300, 0.4, seed=7)
        cls.comp = deflate(cls.xml)
        cls.truth = positions_of(cls.comp)
        assert len(dr.walk_blocks(cls.comp)) == 1, "블록이 하나인 시험 데이터여야 함"

    def test_continue_after_gap(self):
        """앞 4096 B 는 평문, 그 뒤 어딘가가 가려졌다고 보고 여러 위치에서 이어 푼다"""
        done = 0
        for begin in range(4096 + 2000, len(self.comp) - 500, 1373):
            for end in (min(begin + 9000, len(self.comp)), len(self.comp)):
                found = dr.continue_block(self.comp[:4096], self.comp[begin:end], end == len(self.comp))
                self.assertIsNotNone(found, f"{begin}~{end}")
                offset = self.truth.get(begin * 8 + found["start_bit"])
                self.assertIsNotNone(offset, "풀기 시작한 곳이 실제 기호 경계가 아님")
                self.assertEqual(wrong_bytes(found["data"], self.xml, offset), 0)
                self.assertGreater(len(found["data"]) - found["data"].count(dr.UNKNOWN), 0)
                self.assertLess(found["start_bit"], 5000)            # 시작을 맞추느라 버리는 양은 작다
                if end == len(self.comp):
                    self.assertTrue(found["finished"])
                    self.assertEqual(offset + len(found["data"]), len(self.xml))   # 스트림 끝까지 정확히
                done += 1
        self.assertGreater(done, 10)

    def test_prefix_without_whole_header(self):
        """앞부분에 블록 머리가 다 들어 있지 않으면 표를 모른다 → 풀지 않는다"""
        header_end = dr.walk_blocks(self.comp)[0]["header_end"]
        short = self.comp[:header_end // 8 - 2]
        self.assertIsNone(dr.continue_block(short, self.comp[8000:16000], False))
        self.assertIsNone(dr.continue_block(b"", self.comp[8000:16000], False))

    def test_short_run(self):
        self.assertIsNone(dr.continue_block(self.comp[:4096], self.comp[8000:8000 + dr.MIN_RUN - 1], False))

    def test_not_last_block(self):
        """앞부분의 블록이 마지막 블록이 아니면 뒤에서 표가 바뀔 수 있다 → 풀지 않는다 (틀린 글자를 내지 않으려고)"""
        xml = make_xml(4000, 0.3, seed=9)
        comp = deflate(xml, level=6, mem=8)
        blocks = dr.walk_blocks(comp)
        self.assertGreater(len(blocks), 2)
        self.assertFalse(blocks[0]["final"])
        for begin in range(6000, len(comp) - 9000, 7919):
            self.assertIsNone(dr.continue_block(comp[:4096], comp[begin:begin + 9000], False))

    def test_wrong_table(self):
        """다른 문서의 앞부분(= 틀린 표)으로는 풀리지 않는다"""
        other = deflate(make_xml(300, 0.4, seed=8)[::-1] + make_xml(50, 0.9, seed=3))
        for begin in (6000, 9000, 15000):
            self.assertIsNone(dr.continue_block(other[:4096], self.comp[begin:begin + 9000], False))


class TestNewBlock(unittest.TestCase):

    def test_finds_block_start(self):
        xml = make_xml(4000, 0.3, seed=11)
        comp = deflate(xml, level=6, mem=8)
        truth = positions_of(comp)
        starts = [b["start"] for b in dr.walk_blocks(comp)]
        self.assertGreater(len(starts), 2)
        target = starts[2]                                        # 세 번째 블록이 시작하는 비트
        begin = target // 8 - 700                                 # 그보다 700 B 앞에서부터 평문이라고 본다
        found = dr.resync(comp[begin:], at_stream_end=True)
        self.assertIsNotNone(found)
        self.assertEqual(begin * 8 + found["start_bit"], target)
        self.assertEqual(wrong_bytes(found["data"], xml, truth[target]), 0)
        self.assertEqual(truth[target] + len(found["data"]), len(xml))

    def test_nothing_in_noise(self):
        noise = random.Random(5).randbytes(6000)
        self.assertIsNone(dr.resync(noise, at_stream_end=False))
        self.assertIsNone(dr.resync(noise, at_stream_end=True))
        self.assertIsNone(dr.resync(b"short", at_stream_end=False))


class TestSmallFunctions(unittest.TestCase):

    def test_shift_bits(self):
        self.assertEqual(dr.shift_bits(b"\xf0\x0f", 4), b"\xff\x00")
        self.assertEqual(dr.shift_bits(b"abc", 0), b"abc")

    def test_looks_like_text(self):
        text = ("가나다라 마바사 <hp:t>abc</hp:t> 1234 " * 4).encode("utf-8")
        self.assertTrue(dr.looks_like_text(text))
        self.assertTrue(dr.looks_like_text(text[:40] + b"\xff" * 30 + text[40:]))       # 구멍이 섞여도 된다
        self.assertFalse(dr.looks_like_text(b"\xff" * 500))                             # 전부 구멍
        self.assertFalse(dr.looks_like_text(text + b"\x00\x01"))                        # 제어 문자
        self.assertFalse(dr.looks_like_text(b"\t" * 200))                               # 같은 글자만 반복
        self.assertFalse(dr.looks_like_text(text[:60] + b"\xc3\x28" + text[60:]))       # UTF-8 이 아님

    def test_looks_like_xml(self):
        self.assertTrue(dr.looks_like_xml(b'<hp:t>a &amp; b</hp:t><hp:run charPrIDRef="0"/>'))
        self.assertFalse(dr.looks_like_xml(b"abc<<def"))
        self.assertFalse(dr.looks_like_xml(b"abc< def"))
        self.assertFalse(dr.looks_like_xml(b"abc & def ghi jkl mno"))

    def test_walk_blocks(self):
        payload = make_xml(4000, 0.3, seed=2)
        comp = deflate(payload, level=6, mem=8)
        blocks = dr.walk_blocks(comp)
        self.assertTrue(all(b["complete"] for b in blocks))
        self.assertTrue(blocks[-1]["final"])
        self.assertEqual([b["final"] for b in blocks[:-1]], [0] * (len(blocks) - 1))
        partial = dr.walk_blocks(comp[:len(comp) // 2])           # 중간에서 끝나도 거기까지 적는다
        self.assertFalse(partial[-1]["complete"])
        self.assertEqual(dr.walk_blocks(b"\xff\xff\xff\xff"), [])

    def test_fragment_text(self):
        piece = "가나".encode("utf-8") + b"\xff" * 5 + b"abc" + b"\xff"
        self.assertEqual(fragment_text(piece), "가나□[5]abc□[1]")
        self.assertEqual(fragment_text("가".encode("utf-8")[:2] + b"\xff\xff" + b"x"), "□[2]x")   # 잘린 글자는 버린다

    def test_plain_runs(self):
        self.assertEqual(plain_runs(100, 200, [(0, 110), (150, 160), (190, 500)]), [(110, 150), (160, 190)])
        self.assertEqual(plain_runs(100, 200, []), [(100, 200)])
        self.assertEqual(plain_runs(100, 200, [(0, 500)]), [])


class TestAgainstOriginal(unittest.TestCase):

    def test_all_families(self):
        """피해 문서에서 만든 조각: 풀기 시작한 곳이 원본의 실제 경계이고, 값이 나온 바이트가 원본과 같아야 한다"""
        folders = [f for f in sorted((ROOT / "dataset").glob("sim_*")) if any(f.glob("*.hwpx"))]
        if not folders:
            self.skipTest("피해 문서가 없음: 먼저 simulator.py 를 실행")
        problems, victims, count, known, by_method = [], 0, 0, 0, {}
        for folder in folders:
            for victim_path in sorted(folder.glob("*.hwpx")):
                victims += 1
                result = extract(victim_path.read_bytes())
                if not result["fragments"]:
                    continue
                label = json.loads((folder / "labels" / f"{victim_path.stem}.json").read_text(encoding="utf-8"))
                original_path = ORIGINALS / label["original_file"]
                raw = original_path.read_bytes()
                cache = {}
                with zipfile.ZipFile(original_path) as archive:
                    for fragment in result["fragments"]:
                        name = fragment["name"]
                        if name not in archive.namelist():           # 이름을 모르는 조각: 파일 위치로 주인 엔트리를 찾는다
                            begin = fragment["offset"] + fragment["start_bit"] // 8
                            name = None
                            for info in archive.infolist():
                                name_len, extra_len = struct.unpack_from("<HH", raw, info.header_offset + 26)
                                start = info.header_offset + 30 + name_len + extra_len
                                if start <= begin < start + info.compress_size:
                                    name = info.filename
                            if name is None:
                                problems.append(f"{victim_path.name}: 조각이 어느 엔트리에도 속하지 않음")
                                continue
                        if name not in cache:
                            info = archive.getinfo(name)
                            name_len, extra_len = struct.unpack_from("<HH", raw, info.header_offset + 26)
                            start = info.header_offset + 30 + name_len + extra_len
                            cache[name] = (start, positions_of(raw[start:start + info.compress_size]), archive.read(info))
                        start, truth, xml = cache[name]
                        count += 1
                        known += fragment["known"]
                        by_method[fragment["method"]] = by_method.get(fragment["method"], 0) + 1
                        offset = truth.get((fragment["offset"] - start) * 8 + fragment["start_bit"])
                        if offset is None:
                            problems.append(f"{victim_path.name} / {name}: 풀기 시작한 곳이 실제 경계가 아님")
                        elif offset + len(fragment["data"]) > len(xml) or wrong_bytes(fragment["data"], xml, offset):
                            problems.append(f"{victim_path.name} / {name}: 조각이 원본과 다름")
        print(f"\n  피해 문서 {victims}개에서 조각 {count}개 ({by_method}), 값이 나온 {known:,} B 를 원본과 비교")
        for line in problems[:20]:
            print("  [문제]", line)
        self.assertEqual(len(problems), 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
