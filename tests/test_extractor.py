"""
test_extractor.py — 추출 모듈(M3) 테스트

 A. 본문 텍스트: 손으로 만든 section XML 로 section_text 가 문단을 제대로 뽑는지
      - 표 안의 문단, 탭·줄바꿈 요소, 특수 문자(&amp;)
      - XML 을 아무 데서나 잘라도 죽지 않고, 결과가 항상 원본 글자의 앞부분인지
      - 잘린 끝 조각: 열린 채 끝난 <hp:t> 의 글자를 쓰는지, 끄면 이전처럼 닫힌 것만 쓰는지,
        반쯤 잘린 글자·태그·&amp; 표기는 버리는지, 중간이 깨진 XML 에서는 쓰지 않는지
 B. 작은 함수들: 미리보기 텍스트 디코딩, 이미지 형식 판별, 저장용 파일 이름
 C. 정답 대조: dataset 의 피해 문서를 추출해서 원본과 비교
      - complete 로 낸 엔트리는 원본 바이트와 완전히 같아야 한다
      - partial 로 낸 엔트리는 원본의 '앞부분'과 같아야 한다 (암호문이 한 바이트도 섞이면 안 됨)

실행:  python tests/test_extractor.py
"""
import json
import sys
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for folder in ("common", "m2_detector", "m3_recovery"):
    sys.path.insert(0, str(ROOT / "modules" / folder))
from extractor import SECTION, cut_at_end, decode_preview, extract, image_kind, read_section, safe_name, section_text     # noqa: E402

ORIGINALS = ROOT / "dataset" / "originals"
VICTIMS = ROOT / "dataset" / "sim_medusa_v4"

SAMPLE = (
    '<?xml version="1.0" encoding="UTF-8"?>'
    '<hs:sec xmlns:hs="http://www.hancom.co.kr/hwpml/2011/section" xmlns:hp="http://www.hancom.co.kr/hwpml/2011/paragraph">'
    '<hp:p><hp:run><hp:t>첫 문단<hp:tab width="4000"/>탭 뒤</hp:t></hp:run><hp:run><hp:t> 이어짐</hp:t></hp:run></hp:p>'
    '<hp:p><hp:run><hp:tbl><hp:tr><hp:tc><hp:subList><hp:p><hp:run><hp:t>표 안 글자</hp:t></hp:run></hp:p></hp:subList></hp:tc></hp:tr></hp:tbl>'
    '<hp:t>표 뒤<hp:lineBreak/>둘째 줄</hp:t></hp:run></hp:p>'
    '<hp:p><hp:run><hp:t/></hp:run></hp:p>'
    '<hp:p><hp:run><hp:t>A &amp; B &lt;끝&gt;</hp:t></hp:run></hp:p>'
    '</hs:sec>'
).encode("utf-8")
EXPECTED = ["첫 문단\t탭 뒤 이어짐", "표 안 글자", "표 뒤\n둘째 줄", "A & B <끝>"]


class TestSectionText(unittest.TestCase):

    def test_complete_xml(self):
        self.assertEqual(section_text(SAMPLE), EXPECTED)

    def test_cut_anywhere(self):
        """어디서 잘라도 죽지 않고, 결과는 전체 결과의 앞부분이어야 한다"""
        whole = "\n".join(EXPECTED)
        for cut in range(len(SAMPLE)):
            got = "\n".join(section_text(SAMPLE[:cut]))
            self.assertTrue(whole.startswith(got), f"{cut} 바이트에서 자름: {got!r}")

    def test_cut_anywhere_both_settings(self):
        """끝 조각을 켜든 끄든 결과는 원본의 앞부분이고, 켠 쪽이 끈 쪽보다 짧아지지 않는다"""
        whole = "\n".join(EXPECTED)
        gained = 0
        for cut in range(len(SAMPLE) + 1):
            off = "\n".join(section_text(SAMPLE[:cut], keep_tail=False))
            on = "\n".join(section_text(SAMPLE[:cut], keep_tail=True))
            self.assertTrue(whole.startswith(off), f"{cut} 바이트(끔): {off!r}")
            self.assertTrue(whole.startswith(on), f"{cut} 바이트(켬): {on!r}")
            self.assertGreaterEqual(len(on), len(off), f"{cut} 바이트")
            gained += len(on) > len(off)
        self.assertGreater(gained, 0)
        self.assertEqual(section_text(SAMPLE, keep_tail=True), section_text(SAMPLE, keep_tail=False))   # 온전하면 같다

    def test_tail_fragment(self):
        head = SAMPLE[:SAMPLE.index("첫 문단".encode())]
        cases = [                                    # (잘린 XML 의 끝부분, 켰을 때 문단, 끝 조각 글자 수)
            ("첫 문".encode(), ["첫 문"], 3),
            ("첫 문단".encode()[:-1], ["첫 문"], 3),                       # '단' 의 마지막 바이트가 없음 → 그 글자는 버림
            ("첫 문단".encode()[:-2], ["첫 문"], 3),
            ("첫 문단<hp:tab wid".encode(), ["첫 문단"], 4),               # 반쯤 잘린 태그는 버림
            ('첫 문단<hp:tab width="4000"/>탭'.encode(), ["첫 문단\t탭"], 6),
            ("A &amp; B &am".encode(), ["A & B "], 6),                    # 반쯤 잘린 &amp; 는 버림
            ("첫 문단</hp:t></hp:run><hp:run><hp:t>".encode(), ["첫 문단"], 0),   # 열리기만 하고 글자가 없음
            ("첫 문단</hp:t></hp:run><hp:run><hp:t> 이".encode(), ["첫 문단 이"], 2),   # 닫힌 조각 뒤에 이어 붙음
        ]
        for tail, expected, chars in cases:
            with self.subTest(tail=tail):
                self.assertEqual(read_section(head + tail, keep_tail=True), (expected, chars))
        self.assertEqual(read_section(head + "첫 문".encode(), keep_tail=False), ([], 0))             # 끄면 이전 동작

    def test_tail_not_used_when_broken_in_the_middle(self):
        """끝에서 잘린 것이 아니라 중간이 깨진 XML 이면 끝 조각을 쓰지 않는다"""
        head = SAMPLE[:SAMPLE.index("첫 문단".encode())]
        for junk in (b"\x00\x01\x02 more", b"\xff\xfe\xfd\xfc\xfb", b"<<a>b", b"&bogus; and more text"):
            with self.subTest(junk=junk):
                self.assertEqual(read_section(head + "첫 문단".encode() + junk, keep_tail=True), ([], 0))

    def test_cut_at_end(self):
        for rest in (b"", b"<hp:tab wid", b"</hp:", b"&am", "단".encode()[:1], "단".encode()[:2]):
            self.assertTrue(cut_at_end(rest), rest)
        for rest in (b"<a>b", b"&amp; b", b"\x00", b"plain", b"\x80\x80", b"\xe4\xb8\xad\xe4"):
            self.assertFalse(cut_at_end(rest), rest)

    def test_not_xml(self):
        self.assertEqual(section_text(b""), [])
        self.assertEqual(section_text(b"\x00\x01\x02 garbage"), [])


class TestSmallFunctions(unittest.TestCase):

    def test_decode_preview(self):
        self.assertEqual(decode_preview("미리보기".encode("utf-8")), "미리보기")
        self.assertEqual(decode_preview("미리보기".encode("utf-16")), "미리보기")

    def test_image_kind(self):
        self.assertEqual(image_kind(b"\x89PNG\r\n\x1a\n...."), "png")
        self.assertEqual(image_kind(b"\xff\xd8\xff\xe0...."), "jpg")
        self.assertIsNone(image_kind(b"<?xml"))

    def test_safe_name(self):
        self.assertEqual(safe_name("BinData/image1.jpg"), "BinData__image1.jpg")
        name = safe_name('../..\\evil:name?.txt')
        for bad in '/\\:?*"<>|':
            self.assertNotIn(bad, name)


class TestAgainstOriginal(unittest.TestCase):

    def test_whole_dataset(self):
        victims = sorted(VICTIMS.glob("*.hwpx"))
        if not victims:
            self.skipTest("피해 문서가 없음: 먼저 simulator.py 를 실행")
        complete = partial = tails = 0
        problems = []
        for victim_path in victims:
            label = json.loads((VICTIMS / "labels" / f"{victim_path.stem}.json").read_text(encoding="utf-8"))
            result = extract(victim_path.read_bytes())
            with zipfile.ZipFile(ORIGINALS / label["original_file"]) as archive:
                for item in result["items"]:
                    original = archive.read(item["name"])
                    payload = item["payload"]
                    if item["status"] == "complete":
                        complete += 1
                        if payload != original:
                            problems.append(f"{victim_path.name} / {item['name']}: complete 인데 원본과 다름")
                    else:
                        partial += 1
                        if len(payload) >= len(original) or payload != original[:len(payload)]:
                            problems.append(f"{victim_path.name} / {item['name']}: partial 이 원본의 앞부분이 아님")
                    if SECTION.match(item["name"]):          # 끝 조각까지 넣은 본문도 원본 본문의 앞부분이어야 한다
                        whole = "\n".join(section_text(original))
                        got, tail_chars = read_section(payload, keep_tail=True)
                        tails += tail_chars > 0
                        if not whole.startswith("\n".join(got)):
                            problems.append(f"{victim_path.name} / {item['name']}: 끝 조각을 넣은 본문이 원본과 다름")
        print(f"\n  문서 {len(victims)}개: complete {complete}개는 원본과 같은지, partial {partial}개는 원본의 앞부분인지 확인"
              f" (끝 조각을 얻은 section {tails}개 포함)")
        for line in problems[:20]:
            print("  [문제]", line)
        self.assertEqual(len(problems), 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)