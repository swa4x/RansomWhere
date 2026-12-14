# -*- coding: utf-8 -*-
"""
test_probe.py — 손상 구간 자체 계산(damage_probe)과 한 번에 복구·재조립(recover_document) 테스트

실행 (프로젝트 루트에서):  python3 tests/test_probe.py

손상 구간을 복구기에 알려 주지 않는다. 복구기는 피해 파일만 받는다.
손상은 고정 난수(seed)로 만든 바이트를 덮어쓴 무해 손상이다(암호문처럼 규칙이 없는 바이트). 암호화는 쓰지 않는다.
원본(정답)은 assert 에서만 쓴다.
"""
import io
import random
import sys
import tempfile
import unittest
import zipfile
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for folder in ("common", "m1_simulator", "m2_detector", "m3_recovery", "m4_evaluation"):
    sys.path.insert(0, str(ROOT / "modules" / folder))
sys.path.insert(0, str(ROOT / "modules"))
sys.path.insert(0, str(ROOT / "tests"))

import damage_probe as P  # noqa: E402
import engine  # noqa: E402
import rebuild  # noqa: E402
import recover_document  # noqa: E402
import evaluate_family_deflate as E  # noqa: E402
from test_engine import make_doc, span  # noqa: E402

NAME = "Contents/section0.xml"


def damage(data, holes, seed=1):
    rng = random.Random(seed)
    out = bytearray(data)
    for a, b in holes:
        out[a:b] = rng.randbytes(b - a)
    return bytes(out)


def covered(hole, ranges):
    return any(a <= hole[0] and hole[1] <= b for a, b in ranges)


def recovered_elements(section):
    elems = []
    if section["payload"]:
        elems = E.truth_elements(section["payload"]) if section["grade"] == engine.COMPLETE \
            else E.prefix_elements(section["payload"])
    return elems + section["resync_elements"]


class TestFirstBad(unittest.TestCase):
    def test_text_checks(self):
        ok = "<hp:t>가나다 abc</hp:t>".encode()
        self.assertEqual(P.first_bad(ok, b"\x01" * len(ok), 0, lexical=True), -1)
        self.assertEqual(P.first_bad(ok[2:], b"\x01" * (len(ok) - 2), 0, lexical=True), -1)      # 잘린 시작은 허용
        broken = b"abc\xff\xfedef"
        self.assertEqual(P.first_bad(broken, b"\x01" * len(broken)), 3)
        control = b"abc\x02def"
        self.assertEqual(P.first_bad(control, b"\x01" * len(control)), 3)
        self.assertEqual(P.first_bad(control, b"\x01\x01\x01\x00\x01\x01\x01"), -1)              # 모르는 바이트는 보지 않음
        soup = b'ab <hp:r<hp:t> cd'
        self.assertNotEqual(P.first_bad(soup, b"\x01" * len(soup), 0, lexical=True), -1)


class TestProbe(unittest.TestCase):
    def test_clean_document(self):
        data, section = make_doc()
        result = engine.recover(data)
        self.assertEqual((result["ranges_source"], result["ranges"]), ("none", []))
        self.assertEqual(result["probe"]["counts"]["clean"], 5)
        self.assertEqual(result["sections"][NAME]["payload"], section)

    def test_single_hole_is_found_and_text_after_it_recovered(self):
        data, section = make_doc(paragraphs=4000)
        _, start, csize = span(data)
        hole = (start + csize // 2, start + csize // 2 + 500)
        result = engine.recover(damage(data, [hole]))
        self.assertEqual(result["ranges_source"], "probe")
        self.assertTrue(covered(hole, result["ranges"]), result["ranges"])
        self.assertLess(sum(b - a for a, b in result["ranges"]), 500 + 4 * (P.START_MARGIN + P.END_MARGIN + 256))
        got = result["sections"][NAME]
        self.assertEqual((got["grade"], got["crc_verified"]), (engine.PARTIAL, False))
        self.assertTrue(got["payload"] and section.startswith(got["payload"]))
        self.assertGreater(len(got["resync_elements"]), 0)
        self.assertFalse(Counter(recovered_elements(got)) - Counter(E.truth_elements(section)))
        without = engine.recover(damage(data, [hole]), use_probe=False)
        self.assertNotIn(NAME, without["sections"])               # 구간을 모르면 CRC 맞는 것만 → 본문 없음

    def test_tiny_hole(self):
        data, section = make_doc(paragraphs=1500, seed=3)
        _, start, csize = span(data)
        hole = (start + csize - 1500, start + csize - 1484)
        result = engine.recover(damage(data, [hole], seed=4))
        self.assertTrue(covered(hole, result["ranges"]), result["ranges"])
        self.assertTrue(section.startswith(result["sections"][NAME]["payload"]))

    def test_tail_damage(self):
        data, section = make_doc(paragraphs=1500)
        _, start, csize = span(data)
        hole = (start + csize - 700, start + csize)
        result = engine.recover(damage(data, [hole]))
        entry = next(e for e in result["probe"]["entries"] if e["name"] == NAME)
        self.assertEqual(entry["holes"][-1][1], start + csize)
        self.assertTrue(covered(hole, result["ranges"]))
        got = result["sections"][NAME]
        self.assertTrue(got["payload"] and section.startswith(got["payload"]))
        self.assertEqual(got["resync_elements"], [])

    def test_start_damage_gives_nothing_from_that_entry(self):
        data, _ = make_doc(paragraphs=1500)
        _, start, csize = span(data)
        hole = (start + 2, start + 40)                           # 허프만 표가 있는 자리
        result = engine.recover(damage(data, [hole]))
        self.assertTrue(covered(hole, result["ranges"]))
        got = result["sections"].get(NAME)
        self.assertTrue(got is None or (got["payload"] == b"" and got["resync_elements"] == []))

    def test_lost_header_found_by_directory(self):
        data, section = make_doc(paragraphs=4000)
        header, start, csize = span(data)
        holes = [(header, header + 14), (start + csize // 2, start + csize // 2 + 300)]
        result = engine.recover(damage(data, holes))
        self.assertTrue(all(covered(h, result["ranges"]) for h in holes), result["ranges"])
        got = result["sections"][NAME]
        self.assertEqual(got["origin"], "cd")
        self.assertTrue(got["payload"] and section.startswith(got["payload"]))
        self.assertFalse(Counter(recovered_elements(got)) - Counter(E.truth_elements(section)))

    def test_image_damage_is_unknown_not_partial_truth(self):
        data, _ = make_doc(image_bytes=9000)
        _, start, csize = span(data, "BinData/image1.jpg")
        result = engine.recover(damage(data, [(start + 4000, start + 4100)]))
        entry = next(e for e in result["probe"]["entries"] if e["name"] == "BinData/image1.jpg")
        self.assertEqual((entry["state"], entry["holes"]), ("unknown", [(start, start + csize)]))
        image = [e for e in result["entries"] if e["name"] == "BinData/image1.jpg"]
        self.assertFalse(any(e["grade"] == engine.COMPLETE for e in image))

    def test_many_random_holes_never_missed(self):
        rng = random.Random(11)
        missed, wrong, recovered = [], 0, 0
        for trial in range(24):
            data, section = make_doc(paragraphs=rng.choice([300, 1500, 4000]), seed=100 + trial)
            _, start, csize = span(data)
            holes = []
            for _ in range(rng.choice([1, 1, 2])):
                a = start + rng.randrange(0, csize - 20)
                holes.append((a, min(start + csize, a + rng.choice([16, 64, 300, 1000, 4096]))))
            result = engine.recover(damage(data, holes, seed=trial))
            missed += [(trial, h) for h in holes if not covered(h, result["ranges"])]
            got = result["sections"].get(NAME)
            if got:
                self.assertTrue(section.startswith(got["payload"]))
                elems = Counter(recovered_elements(got))
                truth = Counter(E.truth_elements(section))
                wrong += sum((elems - truth).values())
                recovered += sum((elems & truth).values())
        self.assertEqual(missed, [])
        self.assertEqual(wrong, 0)
        self.assertGreater(recovered, 0)


class TestRecoverDocument(unittest.TestCase):
    def test_end_to_end(self):
        data, section = make_doc(paragraphs=4000, image_bytes=20000)
        _, start, csize = span(data)
        header, _, _ = span(data, "BinData/image1.jpg")
        damaged = damage(data, [(start + csize // 2, start + csize // 2 + 600), (header, header + 10)])
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "피해.hwpx"
            source.write_bytes(damaged)
            result, summary, files = recover_document.recover_file(source, Path(folder) / "out")
            self.assertEqual(source.read_bytes(), damaged)                       # 입력은 그대로
            self.assertEqual(len(files), 4)
            self.assertTrue(all(p.is_file() for p in files))
            self.assertIn("자체 계산", summary["damage_ranges_source"])
            strict = files[0].read_bytes()
        with zipfile.ZipFile(io.BytesIO(strict)) as archive:
            self.assertIsNone(archive.testzip())
            self.assertEqual(archive.infolist()[0].filename, "mimetype")
            self.assertIn("BinData/image1.jpg", archive.namelist())              # 헤더 잃은 이미지: 목차 + CRC 로 복구
        original, generated = rebuild.document_text(strict)
        truth = E.truth_elements(section)
        self.assertEqual(original, truth[:len(original)])
        self.assertTrue(0 < len(original) < len(truth))
        self.assertTrue(generated and generated[0].startswith(rebuild.MARK))
        self.assertFalse(summary["rebuild"]["strict"]["hancom_open_checked"])


if __name__ == "__main__":
    unittest.main(verbosity=1)
