"""
simulator.py — Medusa 간헐 암호화 시뮬레이터 (M1)

dataset/originals 의 정상 HWPX 를 Medusa 논문의 규칙대로 암호화해서
dataset/sim_medusa_v4 에 피해 문서와 라벨(JSON)을 만든다.

실행:  python modules/m1_simulator/simulator.py
"""
import hashlib
import json
import struct
import sys
from pathlib import Path

from cryptography.hazmat.primitives import padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

# 이 파일 위치에서 레포 루트를 찾는다. 어느 폴더에서 실행해도 같은 경로를 쓴다.
ROOT = Path(__file__).resolve().parents[2]
ORIGINALS = ROOT / "dataset" / "originals"
OUT_DIR = ROOT / "dataset" / "sim_medusa_v4"

BLOCK = 4096                 # 암호화 단위
FOOTER_SIZE = 344            # 파일 끝에 붙는 푸터 길이
IV = bytes.fromhex("239FF2A9DE93202F24BBA5FAE0A336B1")   # 논문의 고정 IV
BASE_SEED = 1774595871 + 1181                            # 감염 시각 + 누적 파일 수 (논문 예시값)


# ---------------------------------------------------------------- 1. 규칙
def interval_for(size):
    """파일 크기 → 간격 I (논문 Table 2). I 블록마다 한 블록을 암호화한다."""
    if size < 8 * 1024:
        return 1                         # 8KB 미만: 전부 암호화
    if size < 1024 * 1024:
        return 4                         # 8KB ~ 1MB
    if size < 20 * 1024 * 1024:
        return 512                       # 1MB ~ 20MB
    return size // 1228800               # 20MB 이상


def blocks_to_encrypt(block_count, interval):
    """암호화할 블록 번호: 각 주기의 첫 블록(0, I, 2I, ...) + 마지막 블록."""
    chosen = set(range(0, block_count, interval))
    chosen.add(block_count - 1)
    return chosen


# ---------------------------------------------------------------- 2. 키
def make_key(seed):
    """Windows rand() 를 32번 불러 32바이트 키를 만든다 (Medusa 의 약한 난수)."""
    state = seed & 0xFFFFFFFF
    key = bytearray()
    for _ in range(32):
        state = (state * 214013 + 2531011) & 0xFFFFFFFF
        key.append((state >> 16) & 0xFF)     # rand() 결과의 하위 1바이트
    return bytes(key)


# ---------------------------------------------------------------- 3. 암호화
def encrypt_block(key, chunk):
    """AES-256-CBC. 블록마다 같은 키·IV 로 새로 시작한다.
    4096 B 를 꽉 채운 블록은 패딩 없이, 그보다 짧은 마지막 블록은 PKCS7 패딩을 붙인다."""
    if len(chunk) < BLOCK:
        padder = padding.PKCS7(128).padder()
        chunk = padder.update(chunk) + padder.finalize()
    encryptor = Cipher(algorithms.AES(key), modes.CBC(IV)).encryptor()
    return encryptor.update(chunk) + encryptor.finalize()


def decrypt_block(key, chunk, plain_len):
    decryptor = Cipher(algorithms.AES(key), modes.CBC(IV)).decryptor()
    return (decryptor.update(chunk) + decryptor.finalize())[:plain_len]


def make_footer(original_size, interval, key):
    """344 B 푸터 (논문 Fig. 5 의 배치).
        0x00   8 B  'MEDUSA' + 00 00
        0x08   8 B  원본 파일 크기
        0x10   8 B  간격
        0x18 256 B  공격자 공개 키로 암호화된 키  ← 여기서는 가짜 값
        0x118 64 B  공격자 공개 키 해시           ← 여기서는 가짜 값
    """
    fake_key = hashlib.shake_256(b"fake-encrypted-key" + key).digest(256)
    fake_hash = hashlib.sha256(b"fake-public-key").hexdigest().encode("ascii")
    footer = b"MEDUSA\x00\x00" + struct.pack("<QQ", original_size, interval) + fake_key + fake_hash
    assert len(footer) == FOOTER_SIZE
    return footer


def infect(original, seed):
    """원본 바이트 → (피해 문서 바이트, 라벨 dict)"""
    size = len(original)
    interval = interval_for(size)
    key = make_key(seed)
    block_count = (size + BLOCK - 1) // BLOCK
    chosen = blocks_to_encrypt(block_count, interval)

    out = bytearray()
    encrypted_ranges = []                    # 원본 기준 [시작, 끝) 목록
    for index in range(block_count):
        chunk = original[index * BLOCK:(index + 1) * BLOCK]
        if index in chosen:
            out += encrypt_block(key, chunk)
            encrypted_ranges.append([index * BLOCK, index * BLOCK + len(chunk)])
        else:
            out += chunk                     # 건드리지 않는 블록
    padding_len = len(out) - size            # 마지막 블록에 붙은 패딩 길이
    out += make_footer(size, interval, key)

    label = {
        "note": "시뮬레이션으로 만든 파일. 실제 Medusa 피해 파일이 아님",
        "original_size": size,
        "victim_size": len(out),
        "interval": interval,
        "block_count": block_count,
        "encrypted_blocks": sorted(chosen),
        "encrypted_ranges": encrypted_ranges,
        "encrypted_bytes": sum(end - start for start, end in encrypted_ranges),
        "padding_len": padding_len,
        "seed": seed,
        "key_hex": key.hex(),
        "iv_hex": IV.hex(),
        "original_sha256": hashlib.sha256(original).hexdigest(),
        "victim_sha256": hashlib.sha256(bytes(out)).hexdigest(),
    }
    return bytes(out), label


# ---------------------------------------------------------------- 4. 자가 검증
def restore(victim, label):
    """라벨의 키로 복호화해 원본을 되살린다. 시뮬레이터가 제대로 암호화했는지 확인하는 용도."""
    key = bytes.fromhex(label["key_hex"])
    size = label["original_size"]
    chosen = set(label["encrypted_blocks"])
    out = bytearray()
    cursor = 0                               # 피해 문서 안에서 읽는 위치
    for index in range(label["block_count"]):
        plain_len = min(BLOCK, size - index * BLOCK)
        if index in chosen:
            stored_len = plain_len if plain_len == BLOCK else (plain_len // 16 + 1) * 16
            out += decrypt_block(key, victim[cursor:cursor + stored_len], plain_len)
        else:
            stored_len = plain_len
            out += victim[cursor:cursor + stored_len]
        cursor += stored_len
    return bytes(out)


# ---------------------------------------------------------------- 5. 실행
def main():
    files = [Path(arg) for arg in sys.argv[1:]] or sorted(ORIGINALS.glob("*.hwpx"))
    if not files:
        print(f"원본이 없습니다. HWPX 파일을 여기에 넣으세요: {ORIGINALS}")
        return 1
    label_dir = OUT_DIR / "labels"
    label_dir.mkdir(parents=True, exist_ok=True)

    for number, path in enumerate(files):
        original = path.read_bytes()
        victim, label = infect(original, BASE_SEED + number)     # 파일마다 시드가 1씩 늘어난다
        label["original_file"] = path.name
        ok = restore(victim, label) == original

        victim_path = OUT_DIR / f"{path.stem}_medusa.hwpx"
        victim_path.write_bytes(victim)
        (label_dir / f"{path.stem}_medusa.json").write_text(
            json.dumps(label, ensure_ascii=False, indent=2), encoding="utf-8")

        percent = label["encrypted_bytes"] * 100 / max(1, label["original_size"])
        print(f"{path.name}: {label['original_size']:,} B, 간격 I={label['interval']}, "
              f"블록 {label['block_count']}개 중 {len(label['encrypted_blocks'])}개 암호화 ({percent:.1f}%), "
              f"패딩 {label['padding_len']} B, 자가 검증 {'성공' if ok else '실패'}")
        print(f"  → {victim_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())