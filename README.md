# Hi-Res BR Studio

Audiophile 24-bit Hi-Res audio authoring tool for Blu-ray (BDMV) and DVD-Video discs.

Hi-Res BR Studio is a free, open-source GNOME / GTK4 application designed for creating standalone optical discs or ready-to-burn UDF ISO images featuring pure, uncompressed **24-bit LPCM audio** with bit-exact verification.

![Hi-Res BR Studio Main Window](data/screenshots/main-window.png)

## Features

- **24-bit Uncompressed LPCM Output:**
  - **Blu-ray Audio (BDMV):** 24-bit LPCM at 48 kHz, 96 kHz, and 192 kHz (Studio Master) with 1080p HD cover artwork.
  - **DVD-Video Audio:** Official 24-bit LPCM at 48 kHz and 96 kHz (PAL and NTSC).
- **Custom 24-bit LPCM MPEG-2 PS Multiplexer:** Built-in pure-Python DVD multiplexer featuring 27 MHz SCR clock synchronization, 2048-byte sector packetization, private stream 1 (`0xA0`) LPCM headers, and official 12-byte hardware byte-interleaving (overcoming standard FFmpeg/mplex 24-bit DVD limitations).
- **Native UDF 2.50 & ISO Engine:** Direct generation of compliant Blu-ray UDF 2.50 and DVD-Video ISO images.
- **Gapless Playback & Chapters:** Continuous gapless audio stream merging with automatic chapter markers per track.
- **High-Precision Resampling:** Powered by SoX 28-bit precision resampling with TPDF triangular dither when sample-rate conversion is required.
- **Input Format Support:** `FLAC`, `WAV`, `ALAC`, `AIFF`, and `DSD` (`.dsf` / `.dff`).
- **Cover Art Handling:** Full 16:9 widescreen artwork support with automatic centering and black pillarboxing for 1:1 square album covers.
- **EBU R128 Loudness Normalization:** Optional perceptual loudness normalization with configurable target levels (-23, -18, or -14 LUFS) in Preferences.
- **Adaptive Interface:** Built with GTK4 and Libadwaita, featuring automatic 2-column and 3-column layouts, drag-and-drop track reordering, and full support for 13 languages.

## Keyboard Shortcuts

| Shortcut | Action |
| :--- | :--- |
| `<Ctrl> + O` | Add audio tracks |
| `<Ctrl> + I` | Select cover image |
| `<Ctrl> + D` | Choose destination location |
| `<Ctrl> + Backspace` | Clear tracklist |
| `<Ctrl> + Enter` | Create Blu-ray / DVD |
| `<Ctrl> + ,` | Open Preferences |
| `<Ctrl> + ?` / `F1` | Show Keyboard Shortcuts |
| `<Ctrl> + Q` | Quit |

## Dependencies

To build and run from source, the following CLI tools must be available in your `PATH` (or `~/.local/bin`):

- `ffmpeg` and `ffprobe` (audio decoding, SoXR resampling, video rendering)
- `tsmuxer` (Blu-ray BDMV muxing)
- `dvdauthor` (DVD-Video `VIDEO_TS` authoring)
- `mkisofs` or `genisoimage` (ISO image creation)

## Building from Source

    meson setup build
    ninja -C build
    sudo ninja -C build install

Alternatively, open the project directory in **GNOME Builder** and click **Run**.

## Credits & Translations

- **Project Direction, Core Engine, UX/UI & Integration:** Marco P. Cabrera
- **Portuguese (Portugal & Brazil):** Susana Leão
- **Additional Languages (`ca`, `de`, `eu`, `fr`, `gl`, `it`, `ja`, `ru`, `zh_CN`):** Gemini AI
- **Technical Assistance:** Gemini (AI Code Engine)

## License

This project is licensed under the **GNU General Public License v3.0 or later (GPL-3.0-or-later)**. See the [COPYING](COPYING) file for details.
