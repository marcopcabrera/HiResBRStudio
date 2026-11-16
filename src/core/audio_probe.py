# audio_probe.py
#
# Copyright 2026 Marco P. Cabrera
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.
#
# SPDX-License-Identifier: GPL-3.0-or-later

from dataclasses import dataclass
import json
from pathlib import Path
import shutil
import subprocess

from .tool_runner import is_flatpak_sandbox, run_tool


# =============================================================================
# CONSTANTES DE CÓDECS SIN PÉRDIDAS (LOSSLESS)
# =============================================================================

LOSSLESS_CODECS = {
    "flac", "alac", "wavpack", "ape", "tta", "tak", "mlp", "truehd",
    "dsd_lsbf", "dsd_msbf", "dsd_lsbf_planar", "dsd_msbf_planar",
}


# =============================================================================
# MODELO DE METADATOS DE PISTA DE AUDIO
# =============================================================================

@dataclass(frozen=True)
class AudioTrackInfo:
    """
    Representa de forma inmutable las propiedades técnicas y etiquetas
    musicales extraídas de un archivo de audio.
    """
    path: Path
    codec_name: str
    sample_rate: int
    channels: int
    bits_per_sample: int
    duration_sec: float
    artist: str = ""
    album: str = ""

    @property
    def is_lossless(self) -> bool:
        """Indica si el flujo de origen utiliza un códec PCM o sin pérdidas."""
        return self.codec_name.startswith("pcm_") or self.codec_name in LOSSLESS_CODECS

    @property
    def is_hires_24bit(self) -> bool:
        """Indica si la pista cumple resolución Hi-Res nativa (24-bit o DSD)."""
        return self.bits_per_sample >= 24 or self.codec_name.startswith("dsd_")


# =============================================================================
# FUNCIONES DE ANÁLISIS Y EXTRACCIÓN DE AUDIO
# =============================================================================

def probe_audio(path: Path) -> AudioTrackInfo:
    """
    Analiza un archivo multimedia mediante FFprobe para extraer sus parámetros
    de audio (frecuencia, profundidad de bits, duración) y metadatos (artista/álbum).

    Args:
        path: Ruta del archivo de audio a inspeccionar.

    Returns:
        AudioTrackInfo con la información técnica y etiquetas normalizadas.

    Raises:
        ValueError: Si el archivo no contiene ningún flujo de audio válido.
        subprocess.CalledProcessError: Si FFprobe falla al leer el archivo.
    """
    cmd = [
        "ffprobe", "-v", "error",
        "-select_streams", "a:0",
        "-show_entries",
        "stream=codec_name,sample_rate,channels,bits_per_raw_sample,bits_per_sample:"
        "format=duration:format_tags=artist,album_artist,album",
        "-of", "json",
        str(path),
    ]

    # Si corremos en Flatpak sin ffprobe interno, delegar la llamada al host
    if is_flatpak_sandbox() and shutil.which("ffprobe") is None:
        cmd = ["flatpak-spawn", "--host", *cmd]

    proc = subprocess.run(cmd, capture_output=True, text=True, check=True)
    data = json.loads(proc.stdout)
    streams = data.get("streams", [])
    if not streams:
        raise ValueError(f"Sin pista de audio en: {path.name}")

    st = streams[0]
    fmt = data.get("format", {})
    raw_tags = fmt.get("tags") or {}

    # Normalizar claves de etiquetas a minúsculas (FLAC/ID3/MP4 varían en mayúsculas)
    tags = {k.lower(): str(v).strip() for k, v in raw_tags.items() if v}
    artist = tags.get("artist") or tags.get("album_artist") or ""
    album = tags.get("album") or ""

    codec = st.get("codec_name", "")
    bits = int(st.get("bits_per_raw_sample") or st.get("bits_per_sample") or 0)

    # En formatos WAV/AIFF puros, FFprobe a veces omite bits_per_sample;
    # lo inferimos directamente desde el identificador del códec PCM.
    if bits == 0 and codec.startswith("pcm_"):
        if "24" in codec:
            bits = 24
        elif "32" in codec or "f32" in codec or "f64" in codec:
            bits = 32
        elif "16" in codec:
            bits = 16

    return AudioTrackInfo(
        path=path,
        codec_name=codec,
        sample_rate=int(st.get("sample_rate", 0)),
        channels=int(st.get("channels", 0)),
        bits_per_sample=bits,
        duration_sec=float(fmt.get("duration") or 0.0),
        artist=artist,
        album=album,
    )


def extract_track_s24be(
    src_path: Path,
    out_raw: Path,
    target_rate: int,
    needs_resample: bool,
    loudnorm: bool = False,
    target_lufs: float = -23.0,
    threads: int = 0,
) -> int:
    """
    Decodifica y exporta una pista de audio a flujo crudo LPCM de 24-bit Big-Endian
    (pcm_s24be), formato base requerido previo al entrelazado oficial de DVD-Video.

    Args:
        src_path: Ruta del archivo de audio de origen.
        out_raw: Ruta de salida para el flujo binario crudo (.raw).
        target_rate: Frecuencia de muestreo objetivo en Hz (48000 o 96000).
        needs_resample: Si es True, aplica remuestreo audiófilo mediante SoXR.
        loudnorm: Si es True, aplica normalización perceptual EBU R128.
        target_lufs: Nivel de sonoridad objetivo en LUFS (ej. -23.0, -18.0, -14.0).
        threads: Hilos de CPU para FFmpeg (0 = automático).

    Returns:
        Tamaño en bytes del archivo binario crudo generado.

    Raises:
        RuntimeError: Si FFmpeg falla durante la decodificación o filtrado.
    """
    filters = []

    # 1. Normalización EBU R128 opcional con techo de pico real seguro (-1.5 dBTP)
    if loudnorm:
        filters.append(f"loudnorm=I={target_lufs}:TP=-1.5:LRA=11")

    # 2. Remuestreo de máxima precisión (SoXR 28-bit) con dither triangular TPDF
    if needs_resample:
        filters.append(
            f"aresample={target_rate}:resampler=soxr:precision=28:dither_method=triangular"
        )

    cmd = ["ffmpeg", "-y", "-v", "error"]
    if threads > 0:
        cmd += ["-threads", str(threads)]

    # Forzar salida estéreo pura (2 canales) eliminando cualquier flujo de vídeo/carátula incrustada
    cmd += ["-i", str(src_path), "-vn", "-ac", "2"]

    if filters:
        cmd += ["-af", ",".join(filters)]
    else:
        cmd += ["-ar", str(target_rate)]

    cmd += ["-f", "s24be", "-c:a", "pcm_s24be", str(out_raw)]

    proc = run_tool(cmd)
    if proc.returncode != 0:
        raise RuntimeError(f"Error decodificando {src_path.name}:\n{proc.stderr}")

    return out_raw.stat().st_size
