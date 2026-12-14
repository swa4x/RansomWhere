# -*- coding: utf-8 -*-
"""
test_engine.py — 복합 복구 엔진(engine.py)과 재조립(rebuild.py) 테스트

실행 (프로젝트 루트에서):  python3 tests/test_engine.py

손상은 전부 무해한 고정 손상(구간을 0xA5 로 덮어쓰기)이다. 암호화는 쓰지 않는다.
문서는 테스트 안에서 만든 합성 HWPX 다. 원본(정답)은 assert 에서만 쓰고 복구 함수에는 넘기지 않는다.

 A. 목차(Central Directory): EOCD 없이 찾기, 손상 구간 레코드 버리기, 비정상 경로·크기 거르기
 B. 목차 + DEFLATE: 로컬 헤더를 잃은 본문을 목차로 찾아 복구, 위치 미확정이면 후보로만
 C. 엔진 전체: 구간을 모르면 기존 결과 그대로, 기능을 꺼도 기존 결과는 유지, 오추출 0
 D. 재조립: ZIP·XML 구조, 출처 표시, 틀 데이터 구분, strict / extended, DOCTYPE 차단
"""
import io
import random
import struct
import sys
import unittest
import zipfile
from collections import Counter
from pathlib import Path
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[1]
for folder in ("common", "m1_simulator", "m2_detector", "m3_recovery", "m4_evaluation"):
    sys.path.insert(0, str(ROOT / "modules" / folder))
sys.path.insert(0, str(ROOT / "modules"))
sys.path.insert(0, str(ROOT / "tests"))

import engine  # noqa: E402
import rebuild  # noqa: E402
import evaluate_family_deflate as E  # noqa: E402
from test_deflate_family import WithRanges, make_section, punch  # noqa: E402

HEADER_XML = ('<?xml version="1.0" encoding="UTF-8" standalone="yes" ?><hh:head '
              'xmlns:hh="http://www.hancom.co.kr/hwpml/2011/head"><hh:refList><hh:charProperties itemCnt="1">'
              '<hh:charPr id="0"/></hh:charProperties><hh:paraProperties itemCnt="1"><hh:paraPr id="0"/>'
              '</hh:paraProperties></hh:refList></hh:head>').encode()
PREVIEW = "미리보기 첫 줄\r\n미리보기 둘째 줄".encode("utf-16-le")
TEMPLATE = rebuild.load_template(ROOT / "modules" / "m3_recovery" / "blank_template.hwpx")


def make_doc(paragraphs=2500, image_bytes=4000, seed=7, extra=None):
    """mimetype, header, 이미지, 본문, 미리보기 순서의 합성 HWPX. 반환: (bytes, section XML)"""
    section = make_section(paragraphs, seed)
    rng = random.Random(seed + 1)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(zipfile.ZipInfo("mimetype"), b"application/hwp+zip", compress_type=zipfile.ZIP_STORED)
        archive.writestr(zipfile.ZipInfo("Contents/header.xml"), HEADER_XML, compress_type=zipfile.ZIP_DEFLATED)
        archive.writestr(zipfile.ZipInfo("BinData/image1.jpg"), rng.randbytes(image_bytes), zipfile.ZIP_STORED)
        archive.writestr(zipfile.ZipInfo("Contents/section0.xml"), section, compress_type=zipfile.ZIP_DEFLATED)
        archive.writestr(zipfile.ZipInfo("Preview/PrvText.txt"), PREVIEW, compress_type=zipfile.ZIP_DEFLATED)
        for name, payload in (extra or {}).items():
            archive.writestr(zipfile.ZipInfo(name), payload, compress_type=zipfile.ZIP_DEFLATED)
    return buffer.getvalue(), section


def span(data, name="Contents/section0.xml"):
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        info = archive.getinfo(name)
    start = info.header_offset + 30 + len(info.filename.encode())
    return info.header_offset, start, info.compress_size


def run(damaged, ranges, **options):
    with WithRanges(ranges, len(damaged)):
        return engine.recover(damaged, damage_ranges=list(ranges), **options)


def truth_counter(section):
    return Counter(E.truth_elements(section))


# ================================================================ A. 목차
class TestCentralDirectory(unittest.TestCase):
    def test_safe_name(self):
        for bad in ("../evil.xml", "/etc/passwd", "C:\\x", "a\\b", "Contents/../../x", "dir/", "", "a\x01b", "a:b"):
            self.assertFalse(engine.safe_name(bad), bad)
        for good in ("mimetype", "Contents/section0.xml", "BinData/image1.png", "한글/파일.xml"):
            self.assertTrue(engine.safe_name(good), good)

    def test_scan_without_eocd(self):
        data, _ = make_doc()
        whole = engine.scan_central_directory(data)
        self.assertTrue(whole["eocd"])
        self.assertEqual(whole["declared"], 5)
        self.assertEqual(len(whole["records"]), 5)
        at = data.rfind(b"PK\x05\x06")
        ranges = [(at, len(data))]
        cut = engine.scan_central_directory(punch(data, ranges), ranges)
        self.assertFalse(cut["eocd"])
        self.assertEqual([r["name"] for r in cut["records"]], [r["name"] for r in whole["records"]])

    def test_record_in_damage_is_dropped(self):
        data, _ = make_doc()
        records = engine.scan_central_directory(data)["records"]
        victim = records[2]
        ranges = [(victim["cd_offset"] + 20, victim["cd_offset"] + 24)]       # 크기 필드 일부만 손상
        names = [r["name"] for r in engine.scan_central_directory(punch(data, ranges), ranges)["records"]]
        self.assertNotIn(victim["name"], names)
        self.assertEqual(len(names), 4)

    def test_bad_fields_are_rejected(self):
        data, _ = make_doc()
        record = engine.scan_central_directory(data)["records"][3]
        pos = record["cd_offset"]
        for offset, value in ((20, 0x7FFFFFFF), (24, 0x7FFFFFFF), (42, len(data))):   # 압축 크기, 원본 크기, 헤더 위치
            broken = bytearray(data)
            struct.pack_into("<I", broken, pos + offset, value)
            self.assertIsNone(engine.read_cd_record(bytes(broken), pos, []), offset)
        broken = bytearray(data)
        struct.pack_into("<H", broken, pos + 8, 0x0001)                               # 암호화 플래그
        self.assertIsNone(engine.read_cd_record(bytes(broken), pos, []))
        broken = bytearray(data)
        broken[pos + 46:pos + 48] = b".."                                              # 이름을 ../ 로 시작하게
        broken[pos + 48:pos + 49] = b"/"
        self.assertIsNone(engine.read_cd_record(bytes(broken), pos, []))


# ================================================================ B. 목차 + DEFLATE
class TestDirectoryAssisted(unittest.TestCase):
    def test_lfh_lost_data_intact_is_crc_complete(self):
        data, section = make_doc()
        header, start, _ = span(data)
        ranges = [(header, header + 12)]
        result = run(punch(data, ranges), ranges)
        item = next(i for i in result["base"]["items"] if i["name"] == "Contents/section0.xml")
        self.assertTrue(item["from_directory"])                   # 팀 판정 모듈이 목차로 찾음 (헤더는 손상)
        got = result["sections"]["Contents/section0.xml"]
        self.assertEqual((got["origin"], got["grade"], got["crc_verified"], got["location"]),
                         ("cd", engine.COMPLETE, True, "crc"))
        self.assertEqual(got["payload"], section)

    def test_lfh_lost_and_hole_gives_only_true_text(self):
        data, section = make_doc(paragraphs=4000)
        header, start, csize = span(data)
        ranges = [(header, header + 12), (start + csize // 2, start + csize // 2 + 300)]
        result = run(punch(data, ranges), ranges)
        got = result["sections"]["Contents/section0.xml"]
        self.assertEqual((got["origin"], got["grade"], got["crc_verified"]), ("cd", engine.PARTIAL, False))
        self.assertTrue(section.startswith(got["payload"]) and got["payload"])
        self.assertGreater(len(got["resync_elements"]), 0)
        self.assertFalse(Counter(got["resync_elements"]) - truth_counter(section))                # 오추출 0
        without = run(punch(data, ranges), ranges, use_resync=False)
        self.assertEqual(without["sections"]["Contents/section0.xml"]["resync_elements"], [])     # 재동기화를 끄면 앞부분만
        self.assertEqual(without["sections"]["Contents/section0.xml"]["payload"], got["payload"])

    def test_wrong_location_stays_candidate(self):
        data, section = make_doc(paragraphs=4000)
        header, start, csize = span(data)
        record = next(r for r in engine.scan_central_directory(data)["records"] if r["name"] == "Contents/section0.xml")
        broken = bytearray(data)
        struct.pack_into("<I", broken, record["cd_offset"] + 42, header - 7)      # 목차가 가리키는 위치를 틀리게
        ranges = [(header, header + 12)]
        damaged = punch(bytes(broken), ranges)
        directory = engine.scan_central_directory(damaged, ranges)
        located = engine.locate_cd_entries(damaged, directory, set(), ranges)
        mine = next(e for e in located if e["name"] == "Contents/section0.xml")
        self.assertEqual(mine["location"], "candidate")                           # 이웃과 맞물리지 않으면 후보
        got = engine.recover_cd_entry(damaged, mine, ranges)
        self.assertNotEqual(got["grade"], engine.COMPLETE)                        # 틀린 위치로는 CRC 가 맞지 않는다
        result = run(damaged, ranges)                                             # 전체 흐름: 확인된 것만 Complete
        whole = result["sections"].get("Contents/section0.xml")
        if whole is not None and whole["grade"] == engine.COMPLETE:
            self.assertTrue(whole["crc_verified"])
            self.assertEqual(whole["payload"], section)

    def test_stored_image_via_directory(self):
        data, _ = make_doc(image_bytes=6000)
        header, start, csize = span(data, "BinData/image1.jpg")
        ranges = [(header, header + 10)]
        result = run(punch(data, ranges), ranges)
        image = next(e for e in result["entries"] if e["name"] == "BinData/image1.jpg")
        self.assertEqual((image["origin"], image["grade"], image["crc_verified"]), ("cd", engine.COMPLETE, True))
        self.assertEqual(image["payload"], data[start:start + csize])


# ================================================================ C. 엔진 전체
class TestEngine(unittest.TestCase):
    def test_unknown_ranges_changes_nothing(self):
        data, section = make_doc()
        result = engine.recover(data)
        self.assertFalse(result["ranges_known"])
        self.assertEqual(len(result["entries"]), 5)
        self.assertTrue(all(e["grade"] == engine.COMPLETE and e["origin"] == "lfh" for e in result["entries"]))
        self.assertEqual(result["sections"]["Contents/section0.xml"]["payload"], section)
        self.assertEqual(result["orphan"]["segments"], 0)

    def test_base_result_is_kept(self):
        data, _ = make_doc(paragraphs=4000)
        _, start, csize = span(data)
        ranges = [(start + csize // 3, start + csize // 3 + 200)]
        damaged = punch(data, ranges)
        full = run(damaged, ranges)
        bare = run(damaged, ranges, use_cd=False, use_resync=False, use_orphan=False)
        self.assertEqual(full["base"]["text"], bare["base"]["text"])
        self.assertEqual(bare["sections"]["Contents/section0.xml"]["resync_elements"], [])
        self.assertGreater(len(full["sections"]["Contents/section0.xml"]["resync_elements"]), 0)

    def test_preview_only_when_crc_verified(self):
        data, _ = make_doc()
        _, start, csize = span(data, "Preview/PrvText.txt")
        self.assertIn("미리보기 첫 줄", run(data, [(0, 1)])["preview"]["text"] if run(data, [(0, 1)])["preview"] else "")
        ranges = [(start + 2, start + 6)]
        self.assertIsNone(run(punch(data, ranges), ranges)["preview"])

    def test_everything_destroyed(self):
        data, _ = make_doc()
        ranges = [(0, len(data))]
        result = run(punch(data, ranges), ranges)
        self.assertEqual((result["entries"], result["sections"], result["preview"]), ([], {}, None))
        self.assertEqual(result["cd"]["records"], 0)


# ================================================================ D. 재조립
class TestRebuild(unittest.TestCase):
    def check_package(self, built):
        with zipfile.ZipFile(io.BytesIO(built)) as archive:
            self.assertIsNone(archive.testzip())
            infos = archive.infolist()
            self.assertEqual((infos[0].filename, infos[0].compress_type), ("mimetype", zipfile.ZIP_STORED))
            self.assertEqual(archive.read("mimetype"), b"application/hwp+zip")
            for info in infos:
                self.assertTrue(engine.safe_name(info.filename))
                if info.filename.lower().endswith((".xml", ".hpf", ".rdf")):
                    ElementTree.fromstring(archive.read(info))
            return {i.filename for i in infos}

    def test_complete_document(self):
        data, section = make_doc()
        result = engine.recover(data)
        built, report = rebuild.rebuild(result, TEMPLATE, "strict")
        names = self.check_package(built)
        self.assertTrue({"Contents/section0.xml", "Contents/header.xml", "Contents/content.hpf"} <= names)
        self.assertTrue(report["body_from_document"] and report["header_from_document"])
        self.assertFalse(report["hancom_open_checked"])
        self.assertEqual(report["xml_errors"], [])
        source = {e["name"]: e["source"] for e in report["entries"]}
        self.assertEqual(source["Contents/section0.xml"], "recovered")
        self.assertTrue(all(s in ("recovered", "repaired", "template", "generated") or s.startswith(("recovered", "repaired", "template", "generated"))
                            for s in source.values()))
        self.assertGreater(report["counts"]["template"], 0)             # 합성 문서에 없는 version.xml 등은 틀에서 옴
        original, generated = rebuild.document_text(built)
        self.assertEqual(original, E.truth_elements(section))
        self.assertEqual(generated, [])

    def test_partial_body_marks_damage(self):
        data, section = make_doc(paragraphs=4000)
        _, start, csize = span(data)
        ranges = [(start + csize // 2, start + csize // 2 + 300)]
        result = run(punch(data, ranges), ranges)
        strict, report = rebuild.rebuild(result, TEMPLATE, "strict")
        self.check_package(strict)
        original, generated = rebuild.document_text(strict)
        truth = E.truth_elements(section)
        self.assertEqual(original, truth[:len(original)])               # 순서 그대로인 앞부분
        self.assertTrue(0 < len(original) < len(truth))
        self.assertTrue(generated and generated[0].startswith(rebuild.MARK))
        self.assertEqual(report["appendix_fragments"], 0)
        extended, report2 = rebuild.rebuild(result, TEMPLATE, "extended")
        self.check_package(extended)
        original2, generated2 = rebuild.document_text(extended)
        self.assertEqual(original2, original)                           # 부록은 본문에 섞지 않는다
        self.assertGreater(len(generated2), len(generated))
        self.assertGreater(report2["appendix_resync_elements"], 0)

    def test_nothing_recovered_uses_template_and_says_so(self):
        data, _ = make_doc()
        ranges = [(0, len(data))]
        built, report = rebuild.rebuild(run(punch(data, ranges), ranges), TEMPLATE, "strict")
        self.check_package(built)
        self.assertFalse(report["body_from_document"])
        self.assertEqual(report["counts"]["recovered"], 0)
        original, generated = rebuild.document_text(built)
        self.assertEqual(original, [])
        self.assertTrue(generated)

    def test_doctype_xml_is_not_copied(self):
        evil = (b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a SYSTEM "file:///etc/passwd">]>'
                b'<hs:sec xmlns:hs="http://www.hancom.co.kr/hwpml/2011/section">&a;</hs:sec>')
        data, _ = make_doc(extra={"Contents/section1.xml": evil})
        built, report = rebuild.rebuild(engine.recover(data), TEMPLATE, "strict")
        names = self.check_package(built)
        self.assertNotIn("Contents/section1.xml", names)
        self.assertTrue(any("DOCTYPE" in s["reason"] for s in report["skipped"]))
        with zipfile.ZipFile(io.BytesIO(built)) as archive:
            self.assertFalse(any(b"<!ENTITY" in archive.read(n) for n in archive.namelist()))


class TestFlow(unittest.TestCase):
    """부록에 싣는 '이은 글' (engine.flow_paragraphs)"""
    XML = ('<hp:p id="1"><hp:run charPrIDRef="1"><hp:t>출생아 수는 전년보다</hp:t></hp:run>'
           '<hp:run charPrIDRef="12"><hp:t>10</hp:t></hp:run><hp:run charPrIDRef="2"><hp:t> </hp:t></hp:run>'
           '<hp:run charPrIDRef="3"><hp:t>퍼센트 감소하였다</hp:t></hp:run></hp:p>').encode("utf-8")

    def test_short_text_between_pieces_is_kept(self):
        # 4자 미만 토막("10")과 글자 요소 안의 공백을 빼면 사이 글자가 표시 없이 사라진 문장이 된다
        flow = engine.flow_paragraphs(self.XML, b"\x01" * len(self.XML))
        self.assertEqual(flow, ["출생아 수는 전년보다10 퍼센트 감소하였다"])

    def test_unread_short_text_leaves_a_mark(self):
        known = bytearray(b"\x01" * len(self.XML))
        at = self.XML.index(b"<hp:t>10") + 6
        known[at:at + 2] = b"\x00\x00"                    # "10" 을 읽지 못한 경우
        flow = engine.flow_paragraphs(self.XML, bytes(known))
        self.assertEqual(len(flow), 1)
        self.assertIn(engine.HOLE, flow[0])
        self.assertNotIn("전년보다퍼센트", flow[0].replace(" ", ""))

    def test_whitespace_between_tags_is_not_text(self):
        xml = self.XML.replace(b"</hp:run><hp:run", b"</hp:run>\n  <hp:run")
        flow = engine.flow_paragraphs(xml, b"\x01" * len(xml))
        self.assertEqual(flow, ["출생아 수는 전년보다10 퍼센트 감소하였다"])

    def test_fragment_positions_with_multibyte_text(self):
        # 토막 위치(바이트)는 앞의 한글 글자 수와 무관하게 정확해야 한다
        found = engine.D.known_text_fragments(self.XML, b"\x01" * len(self.XML), ())
        self.assertEqual([text for _, text in found], ["출생아 수는 전년보다", "퍼센트 감소하였다"])
        for at, text in found:
            self.assertEqual(self.XML[at:at + len(text.encode("utf-8"))].decode("utf-8"), text)


if __name__ == "__main__":
    unittest.main(verbosity=1)
