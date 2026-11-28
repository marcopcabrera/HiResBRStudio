#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later

import argparse
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from core.bluray_24bit import build_bluray_24bit_disc


def main() -> None:
    parser = argparse.ArgumentParser(description="Test álbum Blu-ray BDMV 24-bit gapless.")
    parser.add_argument("tracks", nargs="+", type=Path, help="Pistas FLAC/WAV de 24-bit")
    parser.add_argument("-i", "--cover", type=Path, default=None, help="Portada PNG/JPG")
    parser.add_argument("-o", "--output", type=Path, default=Path("bd_album_out"))
    parser.add_argument("--rate", type=int, choices=(48000, 96000, 192000), default=192000)
    parser.add_argument("--loudnorm", action="store_true")
    args = parser.parse_args()

    print(f"[*] Compilando {len(args.tracks)} pistas a Blu-ray BDMV 24-bit / {args.rate} Hz...")
    res = build_bluray_24bit_disc(
        tracks=args.tracks,
        output_dir=args.output.resolve(),
        sample_rate=args.rate,
        cover_image=args.cover,
        loudnorm=args.loudnorm,
    )
    print(f"[*] Encoder vídeo : {res.video_encoder}")
    print(f"[*] Capítulos ({len(res.chapters)}): {'; '.join(res.chapters)}")
    print(f"    SHA-256 orig  : {res.original_sha256}")
    print(f"    SHA-256 M2TS  : {res.decoded_sha256}")
    if res.bit_exact:
        print(f"🎉 [OK] BLU-RAY BIT-EXACT listo en: {res.disc_root / 'BDMV'}")
    else:
        print("⚠️ Error en verificación bit-exact.", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
