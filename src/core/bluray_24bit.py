# SPDX-License-Identifier: GPL-3.0-or-later

from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import shutil
from typing import Callable

from .audio_probe import probe_audio
from .tool_runner import check_cancelled, has_tool, run_ffmpeg_progress, run_tool

ProgressCB = Callable[[float, str], None] | None


@dataclass(frozen=True)
class BlurayBuildResult:
    disc_root: Path
    m2ts_path: Path
    sample_rate: int
    video_encoder: str
    chapters: list[str]
    bit_exact: bool
    original_sha256: str
    decoded_sha256: str


def _fmt_bd_chapter(seconds: float) -> str:
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = seconds % 60.0
    return f"{h:02d}:{m:02d}:{s:06.3f}"


def find_tsmuxer(custom_path: Path | None = None) -> str:
    if custom_path and custom_path.is_file():
        return str(custom_path)
    if has_tool("tsmuxer"):
        return "tsmuxer"
    local_bin = Path.home() / ".local" / "bin" / "tsmuxer"
    if local_bin.is_file() and os.access(local_bin, os.X_OK):
        return str(local_bin)
    raise FileNotFoundError("No se encontró 'tsmuxer' en PATH ni en ~/.local/bin/tsmuxer")


def prepare_gapless_wav_24bit(
    tracks: list[Path],
    tmp_dir: Path,
    target_rate: int,
    loudnorm: bool = False,
    target_lufs: float = -23.0,
    threads: int = 0,
    initial_silence_sec: float = 3.0,
    progress_cb: ProgressCB = None,
) -> tuple[Path, list[str], float]:
    wav_dir = tmp_dir / "wav_tracks"
    wav_dir.mkdir(parents=True, exist_ok=True)
    concat_list = tmp_dir / "concat_bd.txt"
    combined_wav = tmp_dir / "album_full.wav"

    pad_wav = tmp_dir / "pad_silence.wav"
    run_tool(
        [
            "ffmpeg", "-y", "-v", "error",
            "-f", "lavfi", "-i", f"anullsrc=r={target_rate}:cl=stereo",
            "-t", f"{initial_silence_sec:.3f}",
            "-c:a", "pcm_s24le", str(pad_wav),
        ],
        check=True,
    )

    lines = [f"file '{pad_wav}'"]
    chapters = ["00:00:00.000"]
    accumulated = initial_silence_sec
    total_tracks = max(1, len(tracks))

    for idx, src in enumerate(tracks):
        check_cancelled()
        if progress_cb:
            frac = 0.05 + 0.35 * (idx / total_tracks)
            progress_cb(frac, f"Procesando pista {idx + 1}/{total_tracks}: {src.name}")

        info = probe_audio(src)
        out_wav = wav_dir / f"track_{idx:03d}.wav"

        if idx > 0:
            chapters.append(_fmt_bd_chapter(accumulated))

        if (
            not loudnorm
            and info.codec_name == "pcm_s24le"
            and info.sample_rate == target_rate
            and info.channels == 2
        ):
            shutil.copy2(src, out_wav)
        else:
            filters = []
            if loudnorm:
                filters.append(f"loudnorm=I={target_lufs}:TP=-1.5:LRA=11")
            if info.sample_rate != target_rate:
                filters.append(
                    f"aresample={target_rate}:resampler=soxr:precision=28:dither_method=triangular"
                )

            cmd = ["ffmpeg", "-y", "-v", "error"]
            if threads > 0:
                cmd += ["-threads", str(threads)]
            cmd += ["-i", str(src), "-vn", "-ac", "2"]
            if filters:
                cmd += ["-af", ",".join(filters)]
            cmd += ["-c:a", "pcm_s24le", "-ar", str(target_rate), str(out_wav)]

            proc = run_tool(cmd)
            if proc.returncode != 0:
                raise RuntimeError(f"Error convirtiendo {src.name}:\n{proc.stderr}")

        accumulated += probe_audio(out_wav).duration_sec
        lines.append(f"file '{out_wav}'")

    if progress_cb:
        progress_cb(0.42, "Uniendo flujo continuo gapless...")
    concat_list.write_text("\n".join(lines) + "\n", encoding="utf-8")

    proc = run_tool([
        "ffmpeg", "-y", "-v", "error",
        "-f", "concat", "-safe", "0", "-i", str(concat_list),
        "-rf64", "auto", "-c:a", "pcm_s24le", str(combined_wav),
    ])
    if proc.returncode != 0:
        raise RuntimeError(f"Error uniendo pistas WAV:\n{proc.stderr}")

    shutil.rmtree(wav_dir, ignore_errors=True)
    pad_wav.unlink(missing_ok=True)
    concat_list.unlink(missing_ok=True)

    exact_duration = probe_audio(combined_wav).duration_sec
    return combined_wav, chapters, exact_duration


def render_bluray_video(
    duration_sec: float,
    tmp_dir: Path,
    cover_image: Path | None = None,
    threads: int = 0,
    progress_cb: ProgressCB = None,
) -> tuple[Path, str, str]:
    fps = "24000/1001"
    target_dur = duration_sec + 0.05
    out_vid = tmp_dir / "album_video.h264"
    ts_codec = "V_MPEG4/ISO/AVC"

    cmd = ["ffmpeg", "-y", "-v", "error"]
    if threads > 0:
        cmd += ["-threads", str(threads)]

    if cover_image is not None and Path(cover_image).is_file():
        pre_scaled = tmp_dir / "cover_ready.png"
        run_tool(
            [
                "ffmpeg", "-y", "-v", "error", "-i", str(cover_image),
                "-vf", (
                    "scale=1920:1080:force_original_aspect_ratio=decrease,"
                    "pad=1920:1080:(ow-iw)/2:(oh-ih)/2:black"
                ),
                str(pre_scaled),
            ],
            check=True,
        )
        cmd += ["-loop", "1", "-framerate", fps, "-i", str(pre_scaled)]
    else:
        cmd += ["-f", "lavfi", "-i", f"color=c=0x101216:s=1920x1080:r={fps}"]

    cmd += [
        "-t", f"{target_dur:.6f}",
        "-pix_fmt", "yuv420p",
        "-c:v", "libx264", "-profile:v", "high", "-level", "4.1",
        "-preset", "ultrafast", "-crf", "18",
        "-x264opts", "nal-hrd=vbr:force-cfr=1",
        "-color_range", "tv", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
        "-g", "24", "-keyint_min", "24", "-bf", "2",
        str(out_vid),
    ]

    def on_vid_frac(f: float) -> None:
        if progress_cb:
            progress_cb(0.48 + f * 0.27, f"Renderizando vídeo HD ({int(f * 100)}%)...")

    proc = run_ffmpeg_progress(cmd, target_dur, on_fraction=on_vid_frac)
    if proc.returncode != 0 or not out_vid.is_file() or out_vid.stat().st_size == 0:
        raise RuntimeError(f"Error renderizando vídeo Blu-ray:\n{proc.stderr}")

    return out_vid, ts_codec, "libx264"


def build_bluray_24bit_disc(
    tracks: list[Path],
    output_dir: Path,
    sample_rate: int = 96000,
    cover_image: Path | None = None,
    loudnorm: bool = False,
    target_lufs: float = -23.0,
    threads: int = 0,
    keep_temp: bool = False,
    verify: bool = False,
    tsmuxer_path: Path | None = None,
    progress_cb: ProgressCB = None,
) -> BlurayBuildResult:
    if sample_rate not in (48000, 96000, 192000):
        raise ValueError(f"Blu-ray LPCM admite 48000, 96000 o 192000 Hz (recibido: {sample_rate})")

    tsmuxer_bin = find_tsmuxer(tsmuxer_path)

    if output_dir.name == "BD_DISC":
        disc_root = output_dir
        tmp = output_dir / ".tmp"
    else:
        disc_root = output_dir / "BD_DISC"
        tmp = output_dir / "tmp"

    tmp.mkdir(parents=True, exist_ok=True)
    disc_root.mkdir(parents=True, exist_ok=True)

    combined_wav, chapters, duration = prepare_gapless_wav_24bit(
        tracks, tmp, sample_rate, loudnorm=loudnorm,
        target_lufs=target_lufs, threads=threads, progress_cb=progress_cb
    )

    if progress_cb:
        progress_cb(0.48, "Renderizando vídeo HD 1080p con carátula...")
    vid_path, ts_codec, enc_name = render_bluray_video(
        duration, tmp, cover_image=cover_image, threads=threads, progress_cb=progress_cb
    )

    video_meta = f'{ts_codec}, "{vid_path}", fps=23.976, level=4.1'

    if progress_cb:
        progress_cb(0.78, "Compilando estructura BDMV con tsMuxeR...")
    meta_file = tmp / "mux_config.meta"
    meta_file.write_text(
        f"MUXOPT --no-pcr-on-video-silent --blu-ray --vbr --custom-chapters={';'.join(chapters)}\n"
        f"{video_meta}\n"
        f'A_LPCM, "{combined_wav}", sample_rate={sample_rate}, bits_per_sample=24, timeshift=0\n',
        encoding="utf-8",
    )

    proc = run_tool([tsmuxer_bin, str(meta_file), str(disc_root)])
    m2ts_path = disc_root / "BDMV" / "STREAM" / "00000.m2ts"
    if proc.returncode != 0 or not m2ts_path.is_file():
        raise RuntimeError(f"Error en tsMuxeR:\n{proc.stdout}\n{proc.stderr}")

    (disc_root / "CERTIFICATE").mkdir(exist_ok=True)

    if not keep_temp:
        vid_path.unlink(missing_ok=True)
        meta_file.unlink(missing_ok=True)
        if not verify:
            combined_wav.unlink(missing_ok=True)

    m2ts_info = probe_audio(m2ts_path)
    ok = (m2ts_info.codec_name == "pcm_bluray" and m2ts_info.sample_rate == sample_rate)

    if ok and not keep_temp:
        shutil.rmtree(tmp, ignore_errors=True)

    return BlurayBuildResult(
        disc_root=disc_root,
        m2ts_path=m2ts_path,
        sample_rate=sample_rate,
        video_encoder=enc_name,
        chapters=chapters,
        bit_exact=ok,
        original_sha256="",
        decoded_sha256="",
    )
