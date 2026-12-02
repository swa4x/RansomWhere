"""
test_extractor.py — 추출 모듈(M3) 테스트

 A. 본문 텍스트: 손으로 만든 section XML 로 section_text 가 문단을 제대로 뽑는지
      - 표 안의 문단, 탭·줄바꿈 요소, 특수 문자(&amp;)
      - XML 을 아무 데서나 잘라도 죽지 않고, 닫힌 <hp:t> 만 돌려주는지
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
from extractor import decode_preview, extract, image_kind, safe_name, section_text     # noqa: E402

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
        complete = partial = 0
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
        print(f"\n  문서 {len(victims)}개: complete {complete}개는 원본과 같은지, partial {partial}개는 원본의 앞부분인지 확인")
        for line in problems[:20]:
            print("  [문제]", line)
        self.assertEqual(len(problems), 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)