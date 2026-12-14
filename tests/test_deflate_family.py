# -*- coding: utf-8 -*-
"""
test_deflate_family.py — 공통 재동기화 모듈(deflate_resync)을 패밀리별 손상 구간에 적용하는 테스트

실행 (프로젝트 루트에서):  python3 tests/test_deflate_family.py

손상은 전부 무해한 고정 손상(구간을 0xA5 로 덮어쓰기)이다. 암호화는 쓰지 않는다.
문서는 테스트 안에서 만든 합성 HWPX 다. 원본(정답)은 assert 와 평가 함수의 채점에서만 쓴다.

 A. 핵심: 순수 Python inflate = zlib, 블록 안 재동기화 지점, 블록 머리 탐색
 B. 통합본 연결(extract_resync): 기존 extractor 결과를 바꾸지 않고 덧붙이는가, 구간을 모르면 그대로인가
 C. 구조 분류 A~G: 손으로 만든 경우
 D. 패밀리 공통: 팀 패턴 11개 설정을 같은 모듈에 넣어 오류·오추출이 없는가
"""
import io
import random
import sys
import tempfile
import unittest
import zipfile
import zlib
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for folder in ("common", "m1_simulator", "m2_detector", "m3_recovery", "m4_evaluation"):
    sys.path.insert(0, str(ROOT / "modules" / folder))
sys.path.insert(0, str(ROOT / "modules"))

import detector  # noqa: E402
import deflate_resync as D  # noqa: E402
import evaluate_family_deflate as E  # noqa: E402
from extractor import extract  # noqa: E402
from patterns import get_pattern  # noqa: E402

SYLLABLES = "가나다라마바사아자차카타파하거너더러머버서어저처커터퍼허고노도로모보소오조초코토포호"


def make_section(paragraphs, seed=7):
    rng = random.Random(seed)
    parts = ['<?xml version="1.0" encoding="UTF-8" standalone="yes" ?>'
             '<hs:sec xmlns:hs="http://www.hancom.co.kr/hwpml/2011/section" '
             'xmlns:hp="http://www.hancom.co.kr/hwpml/2011/paragraph">']
    for i in range(paragraphs):
        words = ["".join(rng.choice(SYLLABLES) for _ in range(rng.randint(2, 5))) for _ in range(rng.randint(4, 12))]
        parts.append('<hp:p id="%d" paraPrIDRef="%d"><hp:run charPrIDRef="%d"><hp:t>%d번 %s</hp:t></hp:run></hp:p>'
                     % (i, rng.randint(0, 20), rng.randint(0, 30), i, " ".join(words)))
    parts.append("</hs:sec>")
    return "".join(parts).encode("utf-8")


def make_hwpx(paragraphs=2500, image_bytes=0, seed=7):
    """mimetype + (무압축 이미지) + section0 + (무압축 이미지) 로 된 합성 HWPX. 반환: (bytes, section XML)"""
    section = make_section(paragraphs, seed)
    rng = random.Random(seed + 1)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(zipfile.ZipInfo("mimetype"), b"application/hwp+zip", compress_type=zipfile.ZIP_STORED)
        if image_bytes:
            archive.writestr(zipfile.ZipInfo("BinData/image1.jpg"), rng.randbytes(image_bytes), zipfile.ZIP_STORED)
        archive.writestr(zipfile.ZipInfo("Contents/section0.xml"), section, compress_type=zipfile.ZIP_DEFLATED)
        if image_bytes:
            archive.writestr(zipfile.ZipInfo("BinData/image2.jpg"), rng.randbytes(image_bytes), zipfile.ZIP_STORED)
    return buffer.getvalue(), section


def section_span(data):
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        info = archive.getinfo("Contents/section0.xml")
    header = info.header_offset
    start = header + 30 + len(info.filename) + int.from_bytes(data[header + 28:header + 30], "little")
    return header, start, info.compress_size


def punch(data, ranges):
    out = bytearray(data)
    for s, e in ranges:
        out[s:e] = bytes([E.FILL]) * (e - s)
    return bytes(out)


class WithRanges:
    """판정 모듈에 손상 구간만 알려 주는 테스트용 도우미 (평가 스크립트와 같은 방식)."""

    def __init__(self, ranges, size):
        self.info = {"family": "test", "ranges": list(ranges), "content_end": size, "mode": "", "note": ""}

    def __enter__(self):
        self.saved = detector.identify
        detector.identify = lambda data: self.info

    def __exit__(self, *exc):
        detector.identify = self.saved


# ================================================================ A. 핵심
class TestCore(unittest.TestCase):
    def test_inflate_equals_zlib(self):
        for data, level in ((make_section(800), 6), (b"abcabcabc hello", 6), (random.Random(1).randbytes(70_000), 0)):
            comp = zlib.compress(data, level)[2:-4]
            status, stop, _, _, out, known = D._run(comp + bytes(16), 0, len(comp) * 8, None, 1 << 26)
            self.assertEqual((status, out), ("final", data))
            self.assertEqual(known.count(1), len(data))

    def test_resync_point_is_true_token_boundary(self):
        data = make_section(1500)
        comp = zlib.compress(data, 6)[2:-4]
        buf, end = comp + bytes(16), len(comp) * 8
        status, block = D.parse_block_header(buf, 0, end)
        self.assertEqual(status, "ok")
        for byte in (4096, 8193, 12345):
            sync = D.resync_point(buf, byte * 8, end, block["tables"])
            self.assertIsNotNone(sync)
            _, stop, _, _, head, _ = D._run(buf, 0, sync, None, 1 << 26)
            self.assertEqual(stop, sync)                           # 처음부터 풀어도 정확히 그 비트에서 토큰이 끝난다
            status, _, _, _, tail, known = D._run(buf, sync, end, block, 1 << 26)
            self.assertEqual(status, "final")
            self.assertEqual(len(head) + len(tail), len(data))
            self.assertTrue(all(o == t for o, k, t in zip(tail, known, data[len(head):]) if k))

    def test_no_block_header_in_random_bytes(self):
        noise = random.Random(4).randbytes(100_000)
        self.assertEqual(list(D.find_dynamic_headers(noise + bytes(16), 0, len(noise) * 8)), [])


# ================================================================ B. 통합본 연결
class TestExtractResync(unittest.TestCase):
    def setUp(self):
        self.data, self.section = make_hwpx(2500)
        self.truth = E.truth_elements(self.section)
        self.header, self.start, self.csize = section_span(self.data)
        self.assertGreater(self.csize, 20_000)

    def test_adds_without_changing_baseline(self):
        ranges = [(self.start + 4096, self.start + 8192)]
        damaged = punch(self.data, ranges)
        with WithRanges(ranges, len(damaged)):
            base = extract(damaged)
            result = D.extract_resync(damaged, keep_bytes=True)
        self.assertTrue(result["damage_ranges_known"])
        self.assertEqual(result["text"], base["text"])             # 기존 결과는 그대로
        self.assertEqual([i["name"] for i in result["items"]], [i["name"] for i in base["items"]])
        report = result["resync_report"][0]
        self.assertEqual([s["kind"] for s in report["segments"]], ["prefix", "inblock"])
        tail = report["segments"][1]
        self.assertEqual(tail["status"], "final")
        self.assertIsNotNone(tail["position"])
        ref = self.section[tail["position"]:tail["position"] + len(tail["out"])]
        self.assertTrue(all(o == t for o, k, t in zip(tail["out"], tail["known"], ref) if k))
        added = result["resync_elements"]["Contents/section0.xml"]
        self.assertFalse(Counter(added) - Counter(self.truth))     # 원본에 없는 요소가 없다
        joined = "\x00".join(self.truth)
        fragments = result["resync_fragments"]["Contents/section0.xml"]
        self.assertTrue(all(f in joined for f in fragments))
        self.assertGreater(sum(map(len, added)) + sum(map(len, fragments)), 0)

    def test_unknown_ranges_means_no_resync(self):
        damaged = punch(self.data, [(self.start + 4096, self.start + 8192)])
        info = {"family": "unknown", "ranges": None, "content_end": len(damaged), "mode": "", "note": ""}
        saved, detector.identify = detector.identify, (lambda data: info)
        try:
            base, result = extract(damaged), D.extract_resync(damaged)
        finally:
            detector.identify = saved
        self.assertFalse(result["damage_ranges_known"])
        self.assertEqual(result["text"], base["text"])
        self.assertEqual(result["resync_elements"], {})

    def test_clean_document_is_untouched(self):
        result = D.extract_resync(self.data)                       # 감염되지 않은 정상 ZIP
        self.assertFalse(result["damage_ranges_known"])
        self.assertEqual(result["resync_report"], [])
        self.assertEqual(sum(len(p) for p in result["text"]) > 0, True)

    def test_lost_table_recovers_nothing(self):
        ranges = [(self.start, self.start + 4096)]                 # 허프만 표가 든 블록 머리가 사라짐
        damaged = punch(self.data, ranges)
        with WithRanges(ranges, len(damaged)):
            result = D.extract_resync(damaged)
        self.assertEqual(result["resync_elements"].get("Contents/section0.xml", []), [])
        self.assertEqual(result["resync_fragments"].get("Contents/section0.xml", []), [])


# ================================================================ C. 구조 분류
class TestClassify(unittest.TestCase):
    SECTION = {"header_offset": 1000, "data_offset": 1051, "compressed_size": 20_000,
               "head_end": 120, "block_starts": [0]}

    def cls(self, ranges, **changes):
        return E.classify_section(dict(self.SECTION, **changes), ranges)[0]

    def test_each_class(self):
        d, c = 1051, 20_000
        self.assertEqual(self.cls([(0, 900), (d + c + 5, d + c + 900)]), "A")
        self.assertEqual(self.cls([(d, d + c)]), "B")
        self.assertEqual(self.cls([(0, d + c + 10)]), "B")                    # 헤더도 걸렸지만 전부 손상이 먼저
        self.assertEqual(self.cls([(900, 1010)]), "C")                        # 헤더만
        self.assertEqual(self.cls([(1040, d + 500)]), "C")                    # 헤더 + 데이터 앞
        self.assertEqual(self.cls([(d + 50, d + 300)]), "D")                  # 표(120 B) 안
        self.assertEqual(self.cls([(d + 5000, d + c + 100)]), "E")            # 뒤 전부
        self.assertEqual(self.cls([(d + 5000, d + 9000)]), "F")
        self.assertEqual(self.cls([(d + 5000, d + 6000), (d + 9000, d + 9500)]), "G")
        self.assertEqual(self.cls([(d + 5000, d + 6000), (d + 9000, d + c)]), "G")   # 마지막 구멍이 끝까지여도 사이에 평문

    def test_adjacent_ranges_count_as_one_hole(self):
        d = 1051
        self.assertEqual(self.cls([(d + 5000, d + 6000), (d + 6000, d + 7000)]), "F")

    def test_exactly_one_class_per_entry(self):
        rng = random.Random(3)
        for _ in range(300):
            cuts = sorted(rng.sample(range(0, 30_000), 4))
            cls, info = E.classify_section(self.SECTION, [(cuts[0], cuts[1]), (cuts[2], cuts[3])])
            self.assertIn(cls, "ABCDEFG")
            if cls in "FG":
                self.assertGreater(info["plain_after"], 0)


# ================================================================ D. 패밀리 공통
class TestAllFamilies(unittest.TestCase):
    """같은 공통 모듈에 패밀리별 손상 구간만 바꿔 넣는다. 오류, 틀린 바이트, 원본에 없는 출력이 없어야 한다."""

    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory()
        cls.paths = []
        # small: 본문 헤더가 파일 맨 앞 / mid: 앞에 5 KB 이미지가 있어 헤더가 첫 4 KB 밖 / large: 1 MiB 넘는 문서
        for name, paragraphs, image in (("small.hwpx", 2500, 0), ("mid.hwpx", 2500, 5_000),
                                        ("large.hwpx", 9000, 1_300_000)):
            data, _ = make_hwpx(paragraphs, image, seed=len(name))
            path = Path(cls.folder.name) / name
            path.write_bytes(data)
            cls.paths.append(path)

    @classmethod
    def tearDownClass(cls):
        cls.folder.cleanup()

    def test_every_run(self):
        import simulator
        self.assertEqual(len(E.RUNS), len(simulator.RUNS))
        applied = Counter()
        for name, label, pattern, params, _ in E.RUNS:
            for path in self.paths:
                ranges = get_pattern(pattern)(path.stat().st_size, params)
                row, entries = E.evaluate_document((name, label, "test", str(path), None, ranges, None))
                where = f"{name} / {path.name}"
                self.assertEqual(row["error"], "", where)
                self.assertEqual(sum(row[k] for k in "ABCDEFG"), row["sections"], where)
                self.assertEqual(row["known_mismatch"], 0, where)
                self.assertEqual(row["wrong_sync"], 0, where)
                self.assertEqual(row["frag_wrong"], 0, where)
                self.assertEqual(row["a_not_in_truth"], row["base_not_in_truth"], where)   # 재동기화가 더한 오추출 없음
                self.assertGreaterEqual(row["a_matched"], row["base_matched"], where)
                if row["actually_applied"]:
                    self.assertEqual(row["structurally_applicable"], 1, where)
                    applied[name] += 1
                if row["full_encrypted"]:
                    self.assertEqual(row["B"], row["sections"], where)
                    self.assertEqual(row["base_matched"], 0, where)
        self.assertGreater(applied["medusa_v4"], 0)                # 적어도 Medusa 에서는 실제로 적용된다

    def test_settings_come_from_team_code(self):
        import simulator
        team = {(pattern, repr(params)) for _, _, pattern, params in simulator.RUNS}
        ours = {(pattern, repr(params)) for _, _, pattern, params, _ in E.RUNS}
        self.assertEqual(team, ours)                               # 팀 실행 설정을 그대로 쓴다


if __name__ == "__main__":
    unittest.main(verbosity=2)
