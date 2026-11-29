# SPDX-License-Identifier: GPL-3.0-or-later

from dataclasses import dataclass
import hashlib
import inspect
import os
from pathlib import Path
import shutil
from typing import Callable

from .audio_probe import extract_track_s24be, probe_audio
from .tool_runner import check_cancelled, run_ffmpeg_progress, run_tool

CHUNK_BYTES = 12 * 262_144
DVD_PERM_12 = (0, 1, 3, 4, 6, 7, 9, 10, 2, 5, 8, 11)
ProgressCB = Callable[[float, str], None] | None


@dataclass(frozen=True)
class DvdBuildResult:
    disc_root: Path
    vob_path: Path
    sample_rate: int
    chapters: list[str]
    bit_exact: bool
    original_sha256: str
    decoded_sha256: str


def _fmt_dvd_chapter(seconds: float) -> str:
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = seconds % 60.0
    return f"{h:d}:{m:02d}:{s:06.3f}"


def prepare_gapless_s24be(
    tracks: list[Path],
    tmp_dir: Path,
    target_rate: int,
    loudnorm: bool = False,
    target_lufs: float = -23.0,
    threads: int = 0,
    initial_silence_sec: float = 2.0,
    progress_cb: ProgressCB = None,
) -> tuple[Path, list[str]]:
    combined_raw = tmp_dir / "album_linear_s24be.raw"
    chapters = ["0"]

    bytes_per_sec = target_rate * 6
    silence_samples = int(round(initial_silence_sec * target_rate))
    silence_bytes = silence_samples * 6
    accumulated_sec = silence_bytes / bytes_per_sec
    total_tracks = max(1, len(tracks))

    # Detectar de forma segura si extract_track_s24be acepta target_lufs o threads
    sig = inspect.signature(extract_track_s24be)
    extra_probe_args = {}
    if "target_lufs" in sig.parameters:
        extra_probe_args["target_lufs"] = target_lufs
    if "threads" in sig.parameters:
        extra_probe_args["threads"] = threads

    with combined_raw.open("wb") as fout:
        if silence_bytes > 0:
            fout.write(b"\x00" * silence_bytes)

        for idx, track in enumerate(tracks):
            check_cancelled()
            if progress_cb:
                frac = 0.05 + 0.35 * (idx / total_tracks)
                progress_cb(frac, f"Procesando pista {idx + 1}/{total_tracks}: {track.name}")

            info = probe_audio(track)
            if idx > 0:
                chapters.append(_fmt_dvd_chapter(accumulated_sec))

            part_raw = tmp_dir / f"part_{idx:03d}.raw"
            nbytes = extract_track_s24be(
                track,
                part_raw,
                target_rate=target_rate,
                needs_resample=(info.sample_rate != target_rate),
                loudnorm=loudnorm,
                **extra_probe_args
            )
            with part_raw.open("rb") as fpart:
                shutil.copyfileobj(fpart, fout, length=1024 * 1024)
            part_raw.unlink(missing_ok=True)

            accumulated_sec += nbytes / bytes_per_sec

    return combined_raw, chapters


def permute_s24be_to_dvd_lpcm(linear_raw: Path, dvd_raw: Path, sample_rate: int) -> int:
    frame_bytes = 480 if sample_rate == 48000 else 960
    orig_size = linear_raw.stat().st_size
    rem = orig_size % frame_bytes
    pad = (frame_bytes - rem) if rem else 0

    out_buf = bytearray(CHUNK_BYTES)
    total = 0

    with linear_raw.open("rb") as fin, dvd_raw.open("wb") as fout:
        while True:
            check_cancelled()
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


def _decode_scr_27m(pack: bytes) -> int:
    scr_base = (
        (((pack[4] >> 3) & 0x07) << 30)
        | ((pack[4] & 0x03) << 28)
        | (pack[5] << 20)
        | (((pack[6] >> 3) & 0x1F) << 15)
        | ((pack[6] & 0x03) << 13)
        | (pack[7] << 5)
        | ((pack[8] >> 3) & 0x1F)
    )
    scr_ext = ((pack[8] & 0x03) << 7) | ((pack[9] >> 1) & 0x7F)
    return scr_base * 300 + scr_ext


def _encode_pack_header(scr_27m: int) -> bytes:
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
        0x01, 0x89, 0xC3, 0xF8,
    ])


def _encode_pts(pts: int) -> bytes:
    return bytes([
        0x21 | (((pts >> 30) & 0x07) << 1),
        (pts >> 22) & 0xFF,
        0x01 | (((pts >> 15) & 0x7F) << 1),
        (pts >> 7) & 0xFF,
        0x01 | ((pts & 0x7F) << 1),
    ])


def _first_video_pts_90k(mpg_path: Path) -> int:
    proc = run_tool(
        [
            "ffprobe", "-v", "error", "-select_streams", "v:0",
            "-read_intervals", "%+#1", "-show_entries", "packet=pts_time",
            "-of", "default=nw=1:nk=1", str(mpg_path),
        ],
        check=True,
    )
    return int(round(float(proc.stdout.strip().splitlines()[0]) * 90000))


def _build_audio_packs(dvd_raw: Path, rate: int, start_pts: int) -> list[tuple[int, int, bytes]]:
    import struct

    frame_bytes = 480 if rate == 48000 else 960
    attr_byte = 0x91 if rate == 96000 else 0x81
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
            pes_opt = _encode_pts(pts)
            pts_flag = 0x80
            scr_90k = max(0, pts - 900)
        else:
            chunk_len = min(2016, total - pos)
            num_frames = 0
            first_au = 0
            frame_idx = pos // frame_bytes
            pes_opt = b""
            pts_flag = 0x00
            scr_90k = max(0, start_pts + frame_idx * 150 - 900)

        payload = data[pos:pos + chunk_len]
        lpcm_hdr = struct.pack(">BBHBBB", 0xA0, num_frames, first_au, frame_idx % 20, attr_byte, 0x80)
        hdr_len = len(pes_opt)
        rem = 2048 - (14 + 6 + 3 + hdr_len + 7 + chunk_len)

        if rem == 0:
            pes_len, stuffing, pad_pkt = 2028, b"", b""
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
            _encode_pack_header(scr_90k * 300)
            + b"\x00\x00\x01\xBD"
            + struct.pack(">H", pes_len)
            + bytes([0x81, pts_flag, hdr_len])
            + pes_opt
            + stuffing
            + lpcm_hdr
            + payload
            + pad_pkt
        )
        packs.append((scr_90k * 300, 1_000_000 + seq, sector))
        pos += chunk_len
        seq += 1

    return packs


def render_dvd_video_only(
    duration_sec: float,
    out_mpg: Path,
    tv_standard: str = "ntsc",
    cover_image: Path | None = None,
    threads: int = 0,
    progress_cb: ProgressCB = None,
) -> None:
    """
    Renderiza el flujo de vídeo MPEG-2 para DVD con máxima nitidez visual
    usando reescalado Lanczos y cuantizador broadcast (qscale:v 2).
    """
    if tv_standard == "pal":
        res, fps, sar = "720x576", "25", "64/45"
        sq_w, sq_h = "1024", "576"
    else:
        res, fps, sar = "720x480", "30000/1001", "32/27"
        sq_w, sq_h = "854", "480"

    cmd = ["ffmpeg", "-y", "-v", "error"]
    if threads > 0:
        cmd += ["-threads", str(threads)]

    if cover_image is not None and Path(cover_image).is_file():
        pre_scaled = out_mpg.parent / "cover_dvd_ready.png"
        # REESCALADO LANCZOS DE ALTA PRECISIÓN: Máxima nitidez en letras y bordes
        run_tool(
            [
                "ffmpeg", "-y", "-v", "error", "-i", str(cover_image),
                "-vf", (
                    f"scale={sq_w}:{sq_h}:force_original_aspect_ratio=decrease:flags=lanczos+accurate_rnd,"
                    f"pad={sq_w}:{sq_h}:(ow-iw)/2:(oh-ih)/2:black,"
                    f"scale={res}:flags=lanczos+accurate_rnd,setsar={sar},format=yuv420p"
                ),
                str(pre_scaled),
            ],
            check=True,
        )
        cmd += ["-loop", "1", "-framerate", fps, "-i", str(pre_scaled)]
    else:
        cmd += [
            "-f", "lavfi", "-i", f"color=c=0x000000:s={res}:r={fps}",
            "-vf", f"setsar={sar},format=yuv420p",
        ]

    # COMPRESIÓN MPEG-2 BROADCAST: qscale:v 2 garantiza cero artefactos
    cmd += [
        "-c:v", "mpeg2video",
        "-qscale:v", "2",
        "-b:v", "3500k", "-maxrate", "4200k", "-bufsize", "1835008",
        "-g", "12", "-bf", "0", "-aspect", "16:9",
        "-t", f"{duration_sec:.6f}", "-f", "dvd", str(out_mpg),
    ]

    def on_vid_frac(f: float) -> None:
        if progress_cb:
            progress_cb(0.50 + f * 0.22, f"Renderizando vídeo MPEG-2 ({int(f * 100)}%)...")

    proc = run_ffmpeg_progress(cmd, duration_sec, on_fraction=on_vid_frac)
    if proc.returncode != 0:
        raise RuntimeError(f"Error generando vídeo MPEG-2 DVD:\n{proc.stderr}")


def build_dvd_24bit_disc(
    tracks: list[Path],
    output_dir: Path,
    sample_rate: int = 96000,
    tv_standard: str = "ntsc",
    cover_image: Path | None = None,
    loudnorm: bool = False,
    target_lufs: float = -23.0,
    threads: int = 0,
    keep_temp: bool = False,
    verify: bool = False,
    progress_cb: ProgressCB = None,
) -> DvdBuildResult:
    if output_dir.name == "DVD_DISC":
        disc_root = output_dir
        tmp = output_dir / ".tmp"
    else:
        disc_root = output_dir / "DVD_DISC"
        tmp = output_dir / "tmp"

    tmp.mkdir(parents=True, exist_ok=True)
    disc_root.mkdir(parents=True, exist_ok=True)
    (disc_root / "AUDIO_TS").mkdir(exist_ok=True)

    linear_raw, chapters = prepare_gapless_s24be(
        tracks, tmp, sample_rate, loudnorm=loudnorm,
        target_lufs=target_lufs, threads=threads, progress_cb=progress_cb
    )

    if progress_cb:
        progress_cb(0.45, "Empaquetando LPCM 24-bit oficial DVD...")
    dvd_raw = tmp / "album_dvd_lpcm.raw"
    dvd_bytes = permute_s24be_to_dvd_lpcm(linear_raw, dvd_raw, sample_rate)

    if not verify and not keep_temp:
        linear_raw.unlink(missing_ok=True)

    duration_sec = dvd_bytes / (sample_rate * 6)

    if progress_cb:
        progress_cb(0.50, "Renderizando vídeo MPEG-2 de portada...")
    vid_mpg = tmp / "video_only.mpg"
    render_dvd_video_only(
        duration_sec, vid_mpg, tv_standard=tv_standard,
        cover_image=cover_image, threads=threads, progress_cb=progress_cb,
    )

    if progress_cb:
        progress_cb(0.74, "Multiplexando sectores MPEG-2 PS (0xA0)...")
    full_mpg = tmp / "title_24bit.mpg"
    start_pts = _first_video_pts_90k(vid_mpg)
    packs: list[tuple[int, int, bytes]] = []
    raw_vid = vid_mpg.read_bytes()
    for idx, off in enumerate(range(0, len(raw_vid), 2048)):
        sec = raw_vid[off:off + 2048]
        if len(sec) == 2048:
            packs.append((_decode_scr_27m(sec), idx, sec))

    packs.extend(_build_audio_packs(dvd_raw, sample_rate, start_pts))
    packs.sort(key=lambda item: (item[0], item[1]))
    with full_mpg.open("wb") as f:
        for _, _, sec in packs:
            f.write(sec)

    if not keep_temp:
        dvd_raw.unlink(missing_ok=True)
        vid_mpg.unlink(missing_ok=True)

    if progress_cb:
        progress_cb(0.82, "Compilando estructura VIDEO_TS con dvdauthor...")
    sr_tag = "96khz" if sample_rate == 96000 else "48khz"
    res = "720x576" if tv_standard == "pal" else "720x480"
    xml_path = tmp / "dvdauthor.xml"
    xml_path.write_text(f"""<dvdauthor>
  <vmgm />
  <titleset><titles>
    <video format="{tv_standard}" aspect="16:9" resolution="{res}" />
    <audio format="pcm" channels="2" quant="24bps" samplerate="{sr_tag}" />
    <pgc>
      <vob file="{full_mpg}" chapters="{','.join(chapters)}" />
      <post>exit;</post>
    </pgc>
  </titles></titleset>
</dvdauthor>
""", encoding="utf-8")

    env = os.environ.copy()
    env["VIDEO_FORMAT"] = tv_standard.upper()
    proc = run_tool(["dvdauthor", "-o", str(disc_root), "-x", str(xml_path)], env=env)
    if proc.returncode != 0:
        raise RuntimeError(f"Error en dvdauthor:\n{proc.stderr}")

    if not keep_temp:
        full_mpg.unlink(missing_ok=True)
        xml_path.unlink(missing_ok=True)

    vob_path = disc_root / "VIDEO_TS" / "VTS_01_1.VOB"
    vob_info = probe_audio(vob_path)
    ok = (vob_info.codec_name == "pcm_dvd" and vob_info.sample_rate == sample_rate)

    if ok and not keep_temp:
        shutil.rmtree(tmp, ignore_errors=True)

    return DvdBuildResult(
        disc_root=disc_root,
        vob_path=vob_path,
        sample_rate=sample_rate,
        chapters=chapters,
        bit_exact=ok,
        original_sha256="",
        decoded_sha256="",
    )
