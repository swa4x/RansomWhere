"""
simulator.py — 간헐 암호화 시뮬레이터 (M1)

dataset/originals 의 정상 HWPX 를 패밀리별 규칙대로 암호화해서
dataset/sim_<실행 이름> 에 피해 문서와 라벨(JSON)을 만든다. 실제 랜섬웨어 피해 파일이 아니다.

    Medusa      논문의 규칙을 이 파일 안에서 직접 구현한다 (infect). 지금까지와 같다.
    그 밖       암호화 구간은 modules/patterns 의 패턴 함수에서 받고 (infect_family),
                구간을 암호문으로 바꾼 뒤 패밀리별 푸터를 붙인다.

암호문은 두 가지로 만든다. 복구 쪽은 키와 암호문 내용을 쓰지 않으므로 실제 패밀리의 알고리즘과 달라도 결과가 같다.
    PAD_TO = 16 (Royal)                     AES-256-CBC. 파일을 16 의 배수까지 0 으로 채운 뒤 암호화
    PAD_TO = 1  (그 밖의 패밀리)             AES-256-CTR. 파일 길이가 변하지 않음

푸터는 여기서 만들고 modules/common/identify.py 가 읽는다. 두 쪽은 서로의 코드를 쓰지 않는다.

실행:
    python modules/m1_simulator/simulator.py                    RUNS 전부
    python modules/m1_simulator/simulator.py --run royal        한 실행만 (쉼표로 여러 개)
    python modules/m1_simulator/simulator.py <원본> ...         지정한 원본만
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
sys.path.insert(0, str(ROOT / "modules"))
from patterns import get_pattern, module_of              # noqa: E402

ORIGINALS = ROOT / "dataset" / "originals"
OUT_DIR = ROOT / "dataset" / "sim_medusa_v4"
MIB = 1024 * 1024

# 만들 피해 문서: (실행 이름, 패밀리, 패턴, 설정). 폴더는 dataset/sim_<실행 이름>
# 실행을 더하거나 빼려면 여기만 고치면 된다. run_all.py 도 이 목록을 쓴다.
RUNS = [
    ("medusa_v4", "medusa", "medusa_interval", None),
    ("royal", "royal", "royal_partial", None),                                   # -ep 50
    ("rhysida", "rhysida", "rhysida_chunk", None),
    ("blackcat", "blackcat", "blackcat_auto", {"extension": "hwpx"}),
    ("agenda_n1p1", "agenda", "agenda_percent", None),                           # Trend Micro 샘플 (2MiB 단위)
    ("agenda_n10p5", "agenda", "agenda_percent",                                 # Dark Atlas 샘플 (1MiB 단위)
     {"n": 10, "p": 5, "unit": MIB, "overrun": 1, "gap_or_unit": True}),
    ("akira", "akira", "akira_auto", None),                                      # 2,000,000 B 이하 앞 절반, 초과 구간 4개 (-n 50)
    ("play_alternate", "play", "play_alternate", None),                          # 1MiB 청크를 하나 걸러 (SentinelOne 관찰)
    ("play_firstlast", "play", "play_firstlast", None),                          # 0x500000 초과는 첫·마지막 청크만 (Chuong Dong)
    ("hyflock", "hyflock", "hyflock_prefix", None),                              # 앞 4,096 B (10월 17일 빌드)
    ("darkside", "darkside", "darkside_fast", None),                             # FAST: 앞 0x80000 B
    ("blackmatter", "blackmatter", "blackmatter_head", None),                    # 앞 1 MiB
    ("lockbit2", "lockbit", "lockbit_head", None),                               # LockBit 2.0: 앞 4 KB
]


def run_dir(run_name):
    return ROOT / "dataset" / f"sim_{run_name}"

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


# ---------------------------------------------------------------- 5. 다른 패밀리
def fake_bytes(tag, key, length):
    """RSA 로 암호화된 키 자리에 넣는 가짜 값 (무작위처럼 보이는 바이트)"""
    return hashlib.shake_256(tag + key).digest(length)


def footer_royal(original_size, percent, key):
    """528 B: RSA 로 암호화한 키와 IV 512, 원본 크기 8, -ep 값 8 (전체 암호화면 100)"""
    return fake_bytes(b"royal", key, 512) + struct.pack("<QQ", original_size, percent)


def footer_rhysida(key):
    """0x40C B: 암호화된 키 0x200, 길이 4, 암호화된 IV 0x200, 길이 4, 버전 4 (값 1)"""
    return (fake_bytes(b"rhysida-key", key, 0x200) + struct.pack("<I", 0x200)
            + fake_bytes(b"rhysida-iv", key, 0x200) + struct.pack("<I", 0x200) + struct.pack("<I", 1))


BLACKCAT_MARKER = bytes.fromhex("1947BCC3")      # 공개 키마다 달라지는 표식. 관측된 값 중 하나 (SecurityScorecard)


def footer_blackcat(key):
    """268 B: 표식 4, RSA 로 암호화한 JSON 256, 길이 00 00 01 00, 같은 표식 4"""
    return BLACKCAT_MARKER + fake_bytes(b"blackcat", key, 256) + bytes.fromhex("00000100") + BLACKCAT_MARKER


def footer_agenda(key):
    """512 B: RSA-4096 으로 감싼 키·nonce·구간·간격. 표시 문자열 없음 (2022 샘플)"""
    return fake_bytes(b"agenda", key, 512)


def footer_akira(original_size, mode, percent, key):
    """534 B: RSA 로 암호화한 키 512, 0 채움 12, 암호화 모드 1 (0 전체, 1 앞부분, 2 분산), 비율 1, 원본 크기 8"""
    return fake_bytes(b"akira", key, 512) + bytes(12) + bytes([mode, percent]) + struct.pack("<Q", original_size)


def _xxh32(data, seed=0):
    """xxHash32. identify.py 의 것과 따로 짠다 (참조 구현의 식을 그대로 옮김)."""
    prime = (0x9E3779B1, 0x85EBCA77, 0xC2B2AE3D, 0x27D4EB2F, 0x165667B1)
    rot = lambda x, r: ((x << r) | (x >> (32 - r))) & 0xFFFFFFFF          # noqa: E731
    pos, length = 0, len(data)
    if length >= 16:
        acc = [(seed + prime[0] + prime[1]) & 0xFFFFFFFF, (seed + prime[1]) & 0xFFFFFFFF,
               seed & 0xFFFFFFFF, (seed - prime[0]) & 0xFFFFFFFF]
        while pos + 16 <= length:
            for lane, value in enumerate(struct.unpack_from("<4I", data, pos)):
                acc[lane] = rot((acc[lane] + value * prime[1]) & 0xFFFFFFFF, 13) * prime[0] & 0xFFFFFFFF
            pos += 16
        result = (rot(acc[0], 1) + rot(acc[1], 7) + rot(acc[2], 12) + rot(acc[3], 18)) & 0xFFFFFFFF
    else:
        result = (seed + prime[4]) & 0xFFFFFFFF
    result = (result + length) & 0xFFFFFFFF
    while pos + 4 <= length:
        result = rot((result + struct.unpack_from("<I", data, pos)[0] * prime[2]) & 0xFFFFFFFF, 17) * prime[3] & 0xFFFFFFFF
        pos += 4
    for byte in data[pos:]:
        result = rot((result + byte * prime[4]) & 0xFFFFFFFF, 11) * prime[0] & 0xFFFFFFFF
    result ^= result >> 15
    result = result * prime[1] & 0xFFFFFFFF
    result ^= result >> 13
    result = result * prime[2] & 0xFFFFFFFF
    return result ^ (result >> 16)


def footer_play(original_size, ranges, chunk, large_limit, key):
    """0x428 B: 표식 16, last_chunk_size 2, skip_chunks 2, large_file_flag 2, small_file_flag 2,
    default_chunk_size 4, 표식의 xxHash32 4, encrypted_chunk_count 8, 암호화된 대칭키 1024

    표식 16 B 의 실제 값과 last_chunk_size, skip_chunks, small_file_flag 에 들어가는 값은 자료에서 확인하지 못했다.
    표식은 가짜 값, 나머지 셋은 0 으로 둔다. 판별 쪽은 이 칸들을 쓰지 않는다."""
    head = fake_bytes(b"play-marker", key, 16)
    return (head + struct.pack("<HHHH", 0, 0, 1 if original_size > large_limit else 0, 0)
            + struct.pack("<II", chunk, _xxh32(head)) + struct.pack("<Q", len(ranges))
            + fake_bytes(b"play-key", key, 1024))


def footer_hyflock(encrypted_length, key):
    """556 B: 암호화된 앞부분 길이 8, 파일별 IV 16, 표식 "HFLKEY01" 8, 실행 ID 12, RSA 로 감싼 대칭키 512
    길이 칸의 바이트 순서는 자료에 없어 리틀엔디언으로 둔다. 실행 ID 는 가짜 값이다."""
    run_id = hashlib.sha256(b"hyflock-run" + key).hexdigest()[:12].encode("ascii")
    return (struct.pack("<Q", encrypted_length) + fake_bytes(b"hyflock-iv", key, 16) + b"HFLKEY01" + run_id
            + fake_bytes(b"hyflock-key", key, 512))


def footer_darkside(key):
    """144 B: RSA-1024 로 암호화한 Salsa20 행렬 128, 그 체크섬 16. 체크섬 계산법을 몰라 가짜 값을 넣는다."""
    return fake_bytes(b"darkside-matrix", key, 128) + fake_bytes(b"darkside-checksum", key, 16)


def footer_blackmatter(key):
    """132 B: 체크섬 4, RSA-1024 로 암호화한 행렬 128. 체크섬 계산법을 몰라 가짜 값을 넣는다."""
    return fake_bytes(b"blackmatter-checksum", key, 4) + fake_bytes(b"blackmatter-matrix", key, 128)


def footer_lockbit2(key):
    """0x200 B: IV·AES 키·원본 크기·블록 크기가 암호화된 채로 들어 있다. 안쪽 배치를 몰라 통째로 가짜 값이다."""
    return fake_bytes(b"lockbit2", key, 0x200)


def infect_family(original, family, pattern, params, seed):
    """원본 바이트 → (피해 문서 바이트, 라벨 dict). Medusa 는 infect 를 쓴다."""
    size = len(original)
    key = make_key(seed)
    module = module_of(pattern)
    func = get_pattern(pattern)
    body = bytearray(original)
    if module.PAD_TO == 16:
        body += bytes(-size % 16)                                # 16 의 배수까지 0 으로 채움
        ranges = func(len(body), params)                         # 규칙이 올린 크기 기준
        for start, end in ranges:
            assert start % 16 == 0 and end % 16 == 0, (start, end)
            encryptor = Cipher(algorithms.AES(key), modes.CBC(IV)).encryptor()
            body[start:end] = encryptor.update(bytes(body[start:end])) + encryptor.finalize()
        cipher = "AES-256-CBC"
    else:
        ranges = func(size, params)
        encryptor = Cipher(algorithms.AES(key), modes.CTR(IV)).encryptor()   # 구간이 바뀌어도 키스트림을 이어서 씀
        for start, end in ranges:
            body[start:end] = encryptor.update(bytes(body[start:end]))
        cipher = "AES-256-CTR"

    whole = bool(ranges) and ranges[0] == (0, len(body))
    if family == "royal":
        percent = (params or {}).get("percent", module.DEFAULTS["percent"])
        footer = footer_royal(size, 100 if whole else percent, key)
    elif family == "rhysida":
        footer = footer_rhysida(key)
    elif family == "blackcat":
        footer = footer_blackcat(key)
    elif family == "agenda":
        footer = footer_agenda(key)
    elif family == "akira":
        percent = (params or {}).get("percent", module.DEFAULTS["percent"])
        limit = (params or {}).get("limit", module.SMALL_LIMIT)
        mode = {"akira_full": 0, "akira_part": 1, "akira_spot": 2}.get(pattern, 1 if size <= limit else 2)
        footer = footer_akira(size, mode, percent, key)
    elif family == "play":
        footer = footer_play(size, ranges, (params or {}).get("chunk", module.CHUNK),
                             (params or {}).get("large_limit", module.LARGE_LIMIT), key)
    elif family == "hyflock":
        footer = footer_hyflock(sum(end - start for start, end in ranges), key)
    elif family == "darkside":
        footer = footer_darkside(key)
    elif family == "blackmatter":
        footer = footer_blackmatter(key)
    elif family == "lockbit":
        footer = footer_lockbit2(key)
    else:
        raise ValueError(f"푸터를 만들 줄 모르는 패밀리: {family}")
    assert len(footer) == module.FOOTER_SIZE, (family, len(footer))
    victim = bytes(body) + footer

    clipped = [[start, min(end, size)] for start, end in ranges if start < size]     # 라벨은 원본 크기 기준
    label = {
        "note": f"시뮬레이션으로 만든 파일. 실제 {family} 피해 파일이 아님 (암호문은 {cipher} 로 만듦)",
        "family": family, "pattern": pattern, "params": params or {},
        "original_size": size, "victim_size": len(victim), "content_size": len(body),
        "footer_size": len(footer), "cipher": cipher,
        "encrypted_ranges": clipped,
        "encrypted_bytes": sum(end - start for start, end in clipped),
        "full": whole,
        "padding_len": len(body) - size,
        "seed": seed, "key_hex": key.hex(), "iv_hex": IV.hex(),
        "original_sha256": hashlib.sha256(original).hexdigest(),
        "victim_sha256": hashlib.sha256(victim).hexdigest(),
    }
    return victim, label


def restore_family(victim, label, pattern, params):
    """라벨의 키로 복호화해 원본을 되살린다 (자가 검증)."""
    key = bytes.fromhex(label["key_hex"])
    body = bytearray(victim[:label["content_size"]])
    if label["cipher"] == "AES-256-CBC":
        for start, end in get_pattern(pattern)(len(body), params):
            decryptor = Cipher(algorithms.AES(key), modes.CBC(IV)).decryptor()
            body[start:end] = decryptor.update(bytes(body[start:end])) + decryptor.finalize()
    else:
        decryptor = Cipher(algorithms.AES(key), modes.CTR(IV)).decryptor()
        for start, end in label["encrypted_ranges"]:
            body[start:end] = decryptor.update(bytes(body[start:end]))
    return bytes(body[:label["original_size"]])


# ---------------------------------------------------------------- 6. 실행
def make_run(run, files, quiet=False):
    """실행 하나의 피해 문서와 라벨을 만든다. 자가 검증이 모두 성공하면 True"""
    run_name, family, pattern, params = run
    out_dir = run_dir(run_name)
    label_dir = out_dir / "labels"
    label_dir.mkdir(parents=True, exist_ok=True)
    all_ok = True
    for number, path in enumerate(files):
        original = path.read_bytes()
        seed = BASE_SEED + number                                # 파일마다 시드가 1씩 늘어난다
        if family == "medusa":
            victim, label = infect(original, seed)
            label.update({"family": family, "pattern": pattern, "params": {}, "footer_size": FOOTER_SIZE,
                          "full": label["encrypted_bytes"] == label["original_size"]})
            ok = restore(victim, label) == original
            detail = f"간격 I={label['interval']}, 블록 {label['block_count']}개 중 {len(label['encrypted_blocks'])}개 암호화"
        else:
            victim, label = infect_family(original, family, pattern, params, seed)
            ok = restore_family(victim, label, pattern, params) == original
            detail = f"{pattern}, 구간 {len(label['encrypted_ranges'])}개"
        label["original_file"] = path.name
        label["run"] = run_name
        all_ok = all_ok and ok

        victim_path = out_dir / f"{path.stem}_{family}.hwpx"
        victim_path.write_bytes(victim)
        (label_dir / f"{path.stem}_{family}.json").write_text(
            json.dumps(label, ensure_ascii=False, indent=2), encoding="utf-8")
        if not quiet:
            percent = label["encrypted_bytes"] * 100 / max(1, label["original_size"])
            print(f"  {path.name}: {label['original_size']:,} B, {detail} ({percent:.1f}%), "
                  f"패딩 {label['padding_len']} B, 자가 검증 {'성공' if ok else '실패'}")
    print(f"[{run_name}] 피해 문서 {len(files)}개 → {out_dir}" + ("" if all_ok else "   ← 자가 검증 실패 있음"))
    return all_ok


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    wanted, quiet, files = None, False, []
    while args:
        arg = args.pop(0)
        if arg == "--run":
            wanted = args.pop(0).split(",")
        elif arg == "--quiet":
            quiet = True
        else:
            files.append(Path(arg))
    files = files or sorted(ORIGINALS.glob("*.hwpx"))
    if not files:
        print(f"원본이 없습니다. HWPX 파일을 여기에 넣으세요: {ORIGINALS}")
        return 1
    runs = [run for run in RUNS if wanted is None or run[0] in wanted]
    if not runs:
        print(f"없는 실행 이름입니다. 가능: {', '.join(run[0] for run in RUNS)}")
        return 1
    ok = True
    for run in runs:
        ok = make_run(run, files, quiet) and ok
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
