"""
test_orphan.py — 헤더 없이 section 찾기 테스트 (orphan_scan.py, extractor 연결)

원본 하나를 골라 section 의 로컬 헤더만 가린 상황을 만들어 확인한다 (원본이 없으면 건너뛴다).

실행:  python tests/test_orphan.py
"""
import struct
import sys
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for folder in ("common", "m2_detector", "m3_recovery"):
    sys.path.insert(0, str(ROOT / "modules" / folder))
import extractor                                                       # noqa: E402
from extractor import section_text, SECTION                            # noqa: E402
from orphan_scan import scan, orphan_runs, read_start, section_words, subtract, UNNAMED    # noqa: E402

ORIGINALS = ROOT / "dataset" / "originals"


def b(text):
    return text.encode("utf-8")


class TestParts(unittest.TestCase):

    def test_subtract(self):
        self.assertEqual(subtract(0, 100, [(10, 20), (15, 30), (90, 200)]), [(0, 10), (30, 90)])
        self.assertEqual(subtract(0, 100, []), [(0, 100)])

    def test_read_start(self):
        xml = b('<?xml version="1.0"?><hs:sec xmlns:hh="x"><hp:p><hp:run><hp:t>가나다</hp:t></hp:run></hp:p></hs:sec>')
        self.assertEqual(read_start(xml), ("sec", True))
        self.assertEqual(read_start(xml[:60]), ("sec", False))                 # 중간에서 끊겨도 맨 위 요소는 읽힌다
        self.assertEqual(read_start(b('<?xml version="1.0"?><hh:head></hh:head>')), ("head", True))
        self.assertIsNone(read_start(xml[:30] + b"\xff" + xml[31:]))           # 구멍이 있으면 '처음부터'가 아니다
        self.assertIsNone(read_start(b("가나다")))

    def test_section_words(self):
        piece = b('RelT') + b"\xff" * 3 + b('zOrder numberingType="TABLE') + b"\xff" * 9 + b("dropcap")
        self.assertGreaterEqual(section_words(piece), 3)
        self.assertEqual(section_words(piece + b"\xff" + b("fontface")), 0)    # header.xml 의 표식이 있으면 section 이 아니다
        self.assertGreaterEqual(section_words(b('xmlns:hh="x" textpos vertpos')), 2)   # xmlns 선언은 표식이 아니다


def fake_judged(raw, path, hidden_name, extra_ranges=()):
    """hidden_name 엔트리의 로컬 헤더만 암호화된 것처럼 꾸민 판정 결과 (나머지 엔트리는 모두 안다)"""
    entries, hidden = [], None
    with zipfile.ZipFile(path) as archive:
        for info in archive.infolist():
            name_len, extra_len = struct.unpack_from("<HH", raw, info.header_offset + 26)
            start = info.header_offset + 30 + name_len + extra_len
            entry = {"name": info.filename, "header_offset": info.header_offset, "data_offset": start,
                     "compressed_size": info.compress_size, "original_size": info.file_size, "method": info.compress_type,
                     "state": "정상", "safe_length": info.compress_size, "crc_ok": True}
            if info.filename == hidden_name:
                hidden = entry
            else:
                entries.append(entry)
    ranges = [(hidden["header_offset"], hidden["header_offset"] + 12)] + [(hidden["data_offset"] + a, hidden["data_offset"] + z)
                                                                         for a, z in extra_ranges]
    judged = {"infected": True, "family": "test", "footer": {"family": "test", "ranges": ranges, "content_end": len(raw)},
              "entries": entries, "counts": {}, "directory": None, "headerless": []}
    return judged, hidden


class TestOnOriginal(unittest.TestCase):

    def setUp(self):
        self.path = None
        for path in sorted(ORIGINALS.glob("*.hwpx")):
            with zipfile.ZipFile(path) as archive:
                infos = [i for i in archive.infolist() if SECTION.match(i.filename) and i.compress_type == 8 and i.compress_size > 20000]
                if infos:
                    self.path, self.name, self.xml = path, infos[0].filename, archive.read(infos[0])
                    break
        if self.path is None:
            self.skipTest("쓸 수 있는 원본이 없음 (dataset/originals)")
        self.raw = self.path.read_bytes()
        self.truth = "\n".join(section_text(self.xml))

    def test_whole_section(self):
        """헤더만 가렸을 때: section 전체를 구멍 없이 찾는다"""
        judged, hidden = fake_judged(self.raw, self.path, self.name)
        found = scan(self.raw, judged)
        self.assertEqual(len(found), 1)
        self.assertTrue(found[0]["from_start"] and found[0]["whole"] and found[0]["is_section"])
        self.assertEqual(found[0]["data_offset"], hidden["data_offset"])
        self.assertEqual(found[0]["data"], self.xml)

    def test_cut_section(self):
        """헤더와 데이터 중간을 가렸을 때: section 의 앞부분을 찾고, 읽은 본문은 원본 본문의 앞부분이다"""
        judged, hidden = fake_judged(self.raw, self.path, self.name, extra_ranges=[(9000, 12000)])
        found = [f for f in scan(self.raw, judged) if f["from_start"]]
        self.assertEqual(len(found), 1)
        self.assertTrue(found[0]["is_section"] and not found[0]["whole"])
        self.assertTrue(self.xml.startswith(found[0]["data"]))
        text = "\n".join(section_text(found[0]["data"], keep_tail=True))
        self.assertTrue(text and self.truth.startswith(text))

    def test_other_entry_is_not_section(self):
        """section 이 아닌 XML 의 헤더를 가렸을 때: 찾더라도 section 으로 보지 않는다"""
        with zipfile.ZipFile(self.path) as archive:
            others = [i.filename for i in archive.infolist()
                      if i.filename.endswith((".xml", ".hpf")) and not SECTION.match(i.filename) and i.compress_type == 8]
        for name in others:
            judged, _ = fake_judged(self.raw, self.path, name)
            self.assertFalse(any(f["is_section"] for f in scan(self.raw, judged)), name)

    def test_nothing_without_ranges(self):
        judged, _ = fake_judged(self.raw, self.path, self.name)
        judged["footer"]["ranges"] = None                                      # 암호화 구간을 모르면 훑지 않는다
        self.assertEqual(orphan_runs(self.raw, judged), [])

    def test_extract_puts_section_into_text(self):
        """extractor 연결: 찾은 section 이 본문에 들어가고, 이어 푼 조각의 값이 원본과 같다"""
        judged, hidden = fake_judged(self.raw, self.path, self.name, extra_ranges=[(9000, 12000)])
        original_judge = extractor.judge
        extractor.judge = lambda data: judged
        try:
            result = extractor.extract(self.raw)
            without = extractor.extract(self.raw, use_orphan=False)
        finally:
            extractor.judge = original_judge
        scanned = [i for i in result["items"] if i["from_scan"]]
        self.assertEqual(len(scanned), 1)
        self.assertEqual(scanned[0]["status"], "partial")
        self.assertFalse(any(i["from_scan"] for i in without["items"]))
        own = "\n".join(section_text(scanned[0]["payload"], keep_tail=True))
        self.assertTrue(self.truth.startswith(own))
        self.assertGreater(sum(len(p) for p in result["text"]), sum(len(p) for p in without["text"]))
        for fragment in result["fragments"]:
            if fragment["name"] != UNNAMED:
                continue
            for part in fragment["picked"]:
                self.assertIn(part["data"], self.xml)                          # 고른 글자는 원본 XML 에 있는 바이트열이다


if __name__ == "__main__":
    unittest.main(verbosity=2)
