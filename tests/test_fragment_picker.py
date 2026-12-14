"""
test_fragment_picker.py — 조각에서 본문 글자 고르기 테스트

실행:  python tests/test_fragment_picker.py
"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for folder in ("common", "m2_detector", "m3_recovery"):
    sys.path.insert(0, str(ROOT / "modules" / folder))
from fragment_picker import pick, lines_of, known_parts, opens_text, closes_text      # noqa: E402
from extractor import extract, fragment_text                                          # noqa: E402

HOLE = b"\xff"


def b(text):
    return text.encode("utf-8")


def lines(piece):
    return lines_of(pick(piece))


class TestKnownParts(unittest.TestCase):

    def test_cut_characters_are_dropped(self):
        piece = b("가")[1:] + b("나다") + b("라")[:2] + HOLE * 3 + b("마")[:1]
        self.assertEqual(known_parts(piece), [(2, b("나다"))])

    def test_positions(self):
        piece = HOLE * 4 + b"abc" + HOLE + b("가")
        self.assertEqual(known_parts(piece), [(4, b"abc"), (8, b("가"))])


class TestPick(unittest.TestCase):

    def test_text_after_t(self):
        self.assertEqual(lines(HOLE * 5 + b("t>본문 글자") + HOLE * 20), ["본문 글자"])
        self.assertEqual(lines(HOLE * 5 + b("t>  49335  ") + HOLE * 20), ["  49335  "])          # 숫자뿐이어도 태그 옆이면 쓴다

    def test_text_before_close(self):
        self.assertEqual(lines(HOLE * 9 + b("2023. 7. 14.</hp:t></hp:run>") + HOLE * 9), ["2023. 7. 14."])

    def test_letters_without_tag(self):
        self.assertEqual(lines(HOLE * 30 + b("개인별 평가") + HOLE * 40), ["개인별 평가"])

    def test_attributes_are_dropped(self):
        self.assertEqual(lines(b('vertsize="110') + HOLE * 3 + b("textheight") + HOLE * 4 + b("83648") + HOLE * 9 + b("pag")), [])
        self.assertEqual(lines(HOLE * 4 + b('name="제목') + HOLE * 4), [])                         # 속성값에 든 한글

    def test_small_holes_join(self):
        piece = HOLE * 20 + b("증") + HOLE * 3 + b("발급 후") + HOLE * 40 + b("다음 줄")
        self.assertEqual(lines(piece), ["증□발급 후", "다음 줄"])

    def test_ascii_between_text(self):
        piece = HOLE * 5 + b("t>가나") + HOLE * 3 + b("12") + HOLE * 3 + b("다") + HOLE * 30 + b("648") + HOLE * 30
        self.assertEqual(lines(piece), ["가나□12□다"])                                             # 끝의 648 은 알 수 없어 버린다

    def test_inline_element(self):
        self.assertEqual(lines(HOLE * 4 + b("t>앞<hp:fwSpace/>뒤</hp:t>")), ["앞", "뒤"])

    def test_entities(self):
        self.assertEqual(lines(HOLE * 4 + b("t>A &amp; B &lt;C&gt;</hp:t>")), ["A & B <C>"])

    def test_other_elements_are_dropped(self):
        self.assertEqual(lines(b('Param name="Command">http://example.org;1;') + HOLE * 20), [])   # 설정값
        self.assertEqual(lines(HOLE * 9 + b("사각형입니다.</hp:shapeComment>") + HOLE * 9), [])
        piece = HOLE * 30 + b("사") + HOLE * 3 + b("각") + HOLE * 9 + b("니다.") + HOLE * 5 + b("shapeComment>") + HOLE * 4 + b("t>본문")
        self.assertEqual(lines(piece), ["본문"])                                                   # 이어진 글자도 함께 버린다
        self.assertEqual(lines(b("<hp:shapeCom") + HOLE * 4 + b("그림입니다.") + HOLE * 3 + b("원본")), [])

    def test_tag_names(self):
        self.assertTrue(all(opens_text(t) for t in (b"t>", b":t>", b"<hp:t>", b">", b"ce/>", b"</hp:run>")))
        self.assertFalse(any(opens_text(t) for t in (b"Comment>", b'name="x">', b"<hp:run>", b"segarray>")))
        self.assertTrue(all(closes_text(t) for t in (b"</hp:t>", b"</hp", b"</", b"<hp:tab/>", b"<hp:lineBreak")))
        self.assertFalse(any(closes_text(t) for t in (b"</hp:shapeComment>", b"</hp:s", b"</hp:tc>")))

    def test_picked_bytes_come_from_piece(self):
        piece = HOLE * 5 + b("t>가나") + HOLE * 3 + b("다라</hp:t>") + HOLE * 30 + b("마바")
        for part in pick(piece):
            self.assertEqual(piece[part["pos"]:part["pos"] + len(part["data"])], part["data"])


class TestHoleNotation(unittest.TestCase):

    def test_number_after_hole(self):
        self.assertEqual(fragment_text(HOLE * 3 + b"712"), "□[3]712")
        self.assertEqual(fragment_text(HOLE * 37 + b"12"), "□[37]12")


class TestOnDataset(unittest.TestCase):

    def test_picked_parts(self):
        """피해 문서의 조각에서 고른 글자는 모두 조각에 값이 나온 바이트이고, 글자로 온전히 읽혀야 한다"""
        folders = [f for f in sorted((ROOT / "dataset").glob("sim_*")) if any(f.glob("*.hwpx"))]
        if not folders:
            self.skipTest("피해 문서가 없음: 먼저 simulator.py 를 실행")
        fragments = chars = 0
        for folder in folders:
            for victim_path in sorted(folder.glob("*.hwpx")):
                for fragment in extract(victim_path.read_bytes())["fragments"]:
                    fragments += 1
                    chars += fragment["chars"]
                    for part in fragment["picked"]:
                        data = part["data"]
                        self.assertEqual(fragment["data"][part["pos"]:part["pos"] + len(data)], data)
                        self.assertNotIn(0xFF, data)
                        data.decode("utf-8")
        print(f"\n  조각 {fragments}개에서 고른 글자 {chars:,}자 확인 (원본과의 대조는 run_all.py 의 1-3 표)")


if __name__ == "__main__":
    unittest.main(verbosity=2)
