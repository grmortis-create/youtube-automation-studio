# tools/

## ffmpeg/ — ffmpeg.exe + ffprobe.exe for the clip engine

The vendored clip engine (`app/vendor/clip_engine`) calls `ffmpeg` and `ffprobe`
by name. `imageio-ffmpeg` ships only `ffmpeg`, so both binaries live here and the
engine worker puts this folder first on its `PATH`.

They are the **gyan.dev FFmpeg 7.1 "essentials" build** — the same build
`imageio-ffmpeg` bundles (its `ffmpeg.exe` is byte-identical, SHA-256
`2ce797a0…af71a3`), with libass, freetype, harfbuzz, libx264 and NVENC.

The `.exe` files are not in git. To restore them:

1. Download `ffmpeg-7.1-essentials_build.zip` from
   <https://github.com/GyanD/codexffmpeg/releases/tag/7.1>.
2. Extract it into an empty folder.
3. Copy `bin/ffmpeg.exe` and `bin/ffprobe.exe` into `tools/ffmpeg/`.

`GET /api/clips/engine` reports `"available": false` with the reason when
`ffprobe.exe` is missing; clips then fall back to the classic renderer.
