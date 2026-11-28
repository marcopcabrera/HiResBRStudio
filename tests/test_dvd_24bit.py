#!/usr/bin/env python3
import hashlib
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys

DVD_PERM_12 = (0, 1, 3, 4, 6, 7, 9, 10, 2, 5, 8, 11)
CHUNK_BYTES = 12 * 262_144


def run(cmd, env=None):
    p = subprocess.run(cmd, env=env, capture_output=True, text=True)
    if p.returncode != 0:
        print("\n[ERROR]", " ".join(cmd))
        print(p.stderr)
        sys.exit(1)
    return p


def probe(path: Path) -> dict:
    p = run([
        "ffprobe", "-v", "error", "-select_streams", "a:0",
        "-show_entries", "stream=codec_name,sample_rate,channels,bits_per_raw_sample,bits_per_sample",
        "-of", "json", str(path),
    ])
    return json.loads(p.stdout)["streams"][0]


def get_first_video_pts_90k(mpg_path: Path) -> int:
    p = run([
        "ffprobe", "-v", "error", "-select_streams", "v:0",
        "-read_intervals", "%+#1", "-show_entries", "packet=pts_time",
        "-of", "default=nw=1:nk=1", str(mpg_path),
    ])
    return int(round(float(p.stdout.strip().splitlines()[0]) * 90000))


def permute_to_dvd(linear_raw: Path, dvd_raw: Path, rate: int) -> int:
    frame_bytes = 480 if rate == 48000 else 960
    orig_size = linear_raw.stat().st_size
    rem = orig_size % frame_bytes
    pad = (frame_bytes - rem) if rem else 0

    out_buf = bytearray(CHUNK_BYTES)
    total = 0

    with linear_raw.open("rb") as fin, dvd_raw.open("wb") as fout:
        while True:
            chunk = fin.read(CHUNK_BYTES)
            if not chunk:
                break
            if len(chunk) < CHUNK_BYTES and pad:
                chunk = chunk + (b"\x00" * pad)
                pad = 0

            n = len(chunk)
            mv_in = memoryview(chunk)
            buf = out_buf if n == CHUNK_BYTES else bytearray(n)
            mv_out = memoryview(buf)
            for dst_i, src_i in enumerate(DVD_PERM_12):
                mv_out[dst_i::12] = mv_in[src_i::12]
            fout.write(buf)
            total += n

        if pad:
            fout.write(b"\x00" * pad)
            total += pad
    return total


def decode_scr_27m(pack: bytes) -> int:
    b32_30 = (pack[4] >> 3) & 0x07
    b29_28 = pack[4] & 0x03
    b27_20 = pack[5]
    b19_15 = (pack[6] >> 3) & 0x1F
    b14_13 = pack[6] & 0x03
    b12_5 = pack[7]
    b4_0 = (pack[8] >> 3) & 0x1F
    scr_base = (
        (b32_30 << 30) | (b29_28 << 28) | (b27_20 << 20)
        | (b19_15 << 15) | (b14_13 << 13) | (b12_5 << 5) | b4_0
    )
    scr_ext = ((pack[8] & 0x03) << 7) | ((pack[9] >> 1) & 0x7F)
    return scr_base * 300 + scr_ext


def encode_pack_header(scr_27m: int) -> bytes:
    scr_base = scr_27m // 300
    scr_ext = scr_27m % 300
    return bytes([
        0x00, 0x00, 0x01, 0xBA,
        0x44 | (((scr_base >> 30) & 0x07) << 3) | ((scr_base >> 28) & 0x03),
        (scr_base >> 20) & 0xFF,
        0x04 | (((scr_base >> 15) & 0x1F) << 3) | ((scr_base >> 13) & 0x03),
        (scr_base >> 5) & 0xFF,
        0x04 | ((scr_base & 0x1F) << 3) | ((scr_ext >> 7) & 0x03),
        0x01 | ((scr_ext & 0x7F) << 1),
        0x01, 0x89, 0xC3, 0xF8,  # mux_rate = 10.08 Mbps (DVD), stuffing = 0
    ])


def encode_pts(pts: int) -> bytes:
    return bytes([
        0x21 | (((pts >> 30) & 0x07) << 1),
        (pts >> 22) & 0xFF,
        0x01 | (((pts >> 15) & 0x7F) << 1),
        (pts >> 7) & 0xFF,
        0x01 | ((pts & 0x7F) << 1),
    ])


def build_audio_packs(dvd_raw: Path, rate: int, start_pts: int) -> list[tuple[int, int, bytes]]:
    frame_bytes = 480 if rate == 48000 else 960
    attr_byte = 0x91 if rate == 96000 else 0x81  # 24-bit, 96k/48k, estéreo
    data = dvd_raw.read_bytes()
    total = len(data)

    packs: list[tuple[int, int, bytes]] = []
    pos = 0
    seq = 0

    while pos < total:
        first_frame_pos = pos if (pos % frame_bytes == 0) else ((pos // frame_bytes) + 1) * frame_bytes
        has_pts = first_frame_pos < min(total, pos + 2004)

        if has_pts:
            chunk_len = min(2004, total - pos)
            end_pos = pos + chunk_len
            num_frames = 1 + ((end_pos - 1 - first_frame_pos) // frame_bytes)
            first_au = (first_frame_pos - pos) + 4
            frame_idx = first_frame_pos // frame_bytes
            pts = start_pts + frame_idx * 150
            pes_opt = encode_pts(pts)
            pts_flag = 0x80
            scr_90k = max(0, pts - 900)
        else:
            chunk_len = min(2018, total - pos)
            num_frames = 0
            first_au = 0
            frame_idx = pos // frame_bytes
            pes_opt = b""
            pts_flag = 0x00
            scr_90k = max(0, start_pts + frame_idx * 150 - 900)

        payload = data[pos:pos + chunk_len]
        lpcm_hdr = struct.pack(">BBHBBB", 0xA0, num_frames, first_au, frame_idx % 20, attr_byte, 0x80)
        hdr_len = len(pes_opt)
        used = 14 + 6 + 3 + hdr_len + 7 + chunk_len
        rem = 2048 - used

        if rem == 0:
            pes_len = 2028
            stuffing = b""
            pad_pkt = b""
        elif rem <= 5:
            pes_len = 2028
            stuffing = b"\xFF" * rem
            hdr_len += rem
            pad_pkt = b""
        else:
            pes_len = 3 + hdr_len + 7 + chunk_len
            stuffing = b""
            pad_pkt = b"\x00\x00\x01\xBE" + struct.pack(">H", rem - 6) + (b"\xFF" * (rem - 6))

        sector = (
            encode_pack_header(scr_90k * 300)
            + b"\x00\x00\x01\xBD"
            + struct.pack(">H", pes_len)
            + bytes([0x81, pts_flag, hdr_len])
            + pes_opt
            + stuffing
            + lpcm_hdr
            + payload
            + pad_pkt
        )
        assert len(sector) == 2048
        packs.append((scr_90k * 300, 1_000_000 + seq, sector))
        pos += chunk_len
        seq += 1

    return packs


def mux_24bit_dvd_ps(video_mpg: Path, dvd_raw: Path, out_mpg: Path, rate: int) -> None:
    start_pts = get_first_video_pts_90k(video_mpg)
    packs: list[tuple[int, int, bytes]] = []

    raw_vid = video_mpg.read_bytes()
    for idx, off in enumerate(range(0, len(raw_vid), 2048)):
        sec = raw_vid[off:off + 2048]
        if len(sec) == 2048:
            packs.append((decode_scr_27m(sec), idx, sec))

    packs.extend(build_audio_packs(dvd_raw, rate, start_pts))
    packs.sort(key=lambda item: (item[0], item[1]))

    with out_mpg.open("wb") as f:
        for _, _, sec in packs:
            f.write(sec)


def sha256_prefix(path: Path, limit: int) -> str:
    h = hashlib.sha256()
    rem = limit
    with path.open("rb") as f:
        while rem > 0:
            b = f.read(min(1024 * 1024, rem))
            if not b:
                break
            h.update(b)
            rem -= len(b)
    return h.hexdigest()


def main():
    if len(sys.argv) < 2:
        print("Uso: python3 test_dvd_24bit.py /ruta/a/tu_audio_24bit.flac")
        sys.exit(1)

    src = Path(sys.argv[1]).expanduser().resolve()
    info = probe(src)
    rate = int(info["sample_rate"])
    print(f"1) Archivo: {src.name} -> {info['codec_name']} | {rate} Hz | {info['channels']} ch")

    if rate not in (48000, 96000):
        print("   (Remuestreando a 96000 Hz con SoXR para prueba DVD...)")
        rate = 96000

    out_dir = Path("dvd_test_out").resolve()
    tmp = out_dir / "tmp"
    disc = out_dir / "DVD_DISC"
    tmp.mkdir(parents=True, exist_ok=True)
    if disc.exists():
        shutil.rmtree(disc)

    linear_raw = tmp / "linear.raw"
    dvd_raw = tmp / "dvd.raw"
    vid_mpg = tmp / "video_only.mpg"
    mpg = tmp / "title.mpg"
    xml = tmp / "dvdauthor.xml"

    print("2) Extrayendo PCM lineal 24-bit...")
    run(["ffmpeg", "-y", "-v", "error", "-i", str(src), "-vn", "-ac", "2",
         "-af", f"aresample={rate}:resampler=soxr:precision=28:dither_method=triangular",
         "-f", "s24be", "-c:a", "pcm_s24be", str(linear_raw)])

    print("3) Reordenando bytes a formato oficial DVD (bloques de 12B)...")
    dvd_bytes = permute_to_dvd(linear_raw, dvd_raw, rate)
    dur = dvd_bytes / (rate * 6)

    print("4) Generando flujo MPEG-2 de vídeo (-f dvd solo vídeo)...")
    run([
        "ffmpeg", "-y", "-v", "error",
        "-f", "lavfi", "-i", "color=c=0x101216:s=720x480:r=30000/1001",
        "-c:v", "mpeg2video", "-b:v", "1500k", "-maxrate", "3000k", "-bufsize", "1835008",
        "-g", "12", "-bf", "2", "-pix_fmt", "yuv420p", "-aspect", "16:9",
        "-t", f"{dur:.6f}", "-f", "dvd", str(vid_mpg),
    ])

    print("5) Multiplexando LPCM 24-bit (substream 0xA0) en Python puro...")
    mux_24bit_dvd_ps(vid_mpg, dvd_raw, mpg, rate)

    print("6) Compilando VIDEO_TS con dvdauthor...")
    sr_tag = "96khz" if rate == 96000 else "48khz"
    xml.write_text(f"""<dvdauthor>
  <vmgm />
  <titleset><titles>
    <video format="ntsc" aspect="16:9" resolution="720x480" />
    <audio format="pcm" channels="2" quant="24bps" samplerate="{sr_tag}" />
    <pgc><vob file="{mpg}" /></pgc>
  </titles></titleset>
</dvdauthor>
""", encoding="utf-8")
    env = os.environ.copy()
    env["VIDEO_FORMAT"] = "NTSC"
    da = run(["dvdauthor", "-o", str(disc), "-x", str(xml)], env=env)
    if da.stderr.strip():
     print(da.stderr.strip())

    vob = disc / "VIDEO_TS" / "VTS_01_1.VOB"
    vob_info = probe(vob)
    dec_raw = tmp / "decoded.raw"
    run(["ffmpeg", "-y", "-v", "error", "-i", str(vob), "-vn",
         "-f", "s24be", "-c:a", "pcm_s24be", str(dec_raw)])

    orig_size = linear_raw.stat().st_size
    h1 = sha256_prefix(linear_raw, orig_size)
    h2 = sha256_prefix(dec_raw, orig_size)

    print("\n=== RESULTADO ===")
    print(f"VOB detectado : {vob_info['codec_name']} | {vob_info['sample_rate']} Hz")
    print(f"SHA-256 orig  : {h1}")
    print(f"SHA-256 VOB   : {h2}")
    if vob_info["codec_name"] == "pcm_dvd" and h1 == h2:
        print(f"🎉 ¡ÉXITO BIT-EXACT! Prueba reproducir: {vob}")
    else:
        print("⚠️ No coincide bit-a-bit.")


if __name__ == "__main__":
    main()
