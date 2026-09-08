"""Download the MiniMax H3 weights this machine can actually run.

Why these files and not the official ones
-----------------------------------------
MiniMax open-sourced H3 on 2026-08-03. The official Comfy-Org repackage is 477 GB
across every precision, and its smallest text encoder is a 32B model in NVFP4 —
a Blackwell-only format. This machine has an RTX 2070 SUPER: Turing, sm_75, 8 GB,
with no FP8 and no FP4 support at all.

So this installs the community low-VRAM recipe instead, which is the one actually
tested on 8 GB cards:

  * the diffusion model in **W4A8** (4-bit weights, 8-bit activations) — Turing has
    INT8 tensor cores, so the activation path is native
  * a **Qwen3-VL 4B** text encoder plus a ClipProj matrix, standing in for the
    official 32B encoder
  * the video VAE in INT8

Total ≈ 21.6 GB rather than 477 GB.

Run:  python -m scripts.install_minimax_h3            (download)
      python -m scripts.install_minimax_h3 --check    (report only)
"""
from __future__ import annotations

import sys
from pathlib import Path

for _s in (sys.stdout, sys.stderr):          # UTF-8: this prints a ✓
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass

COMFY = Path(r"E:\comfyui-h3")

# (repo_id, filename_in_repo, comfy_subfolder, approx_gb, what_it_is)
FILES = [
    ("starsfriday/MiniMax-H3-w4a8",
     "minimax_h3_fl2va_pruned_w4a8_mixed.safetensors",
     "diffusion_models", 12.54,
     "H3 FL2VA diffusion model, 4-bit weights / 8-bit activations"),
    ("Stick9190/qwen3vl_4b_int8_convrot",
     "qwen3vl_4b_int8_convrot.safetensors",
     "text_encoders", 5.37,
     "Qwen3-VL 4B text encoder (stands in for the official 32B)"),
    ("Kijai/MiniMax-H3-experimental",
     "minimax_h3_video_vae_int8_convrot.safetensors",
     "vae", 3.17,
     "H3 video VAE, INT8"),
    ("NicoLab28/ClipProj-MiniMax-H3",
     "mmh3-4b-ClipProj-v3-mlp.safetensors",
     "clip_projections", 0.50,
     "projection matrix pairing the 4B encoder to H3 (must match the 4B encoder)"),
]


def target(subfolder: str, filename: str) -> Path:
    return COMFY / "models" / subfolder / filename


def report() -> int:
    missing = 0
    print(f"ComfyUI for H3: {COMFY}")
    print(f"{'file':62s} {'size':>8s}  state")
    for _repo, filename, sub, gb, _what in FILES:
        p = target(sub, filename)
        if p.exists():
            have = p.stat().st_size / 1e9
            state = f"✓ present ({have:.2f} GB)"
        else:
            state = "— missing"
            missing += 1
        print(f"  {sub + '/' + filename:60s} {gb:6.2f} GB  {state}")
    total = sum(f[3] for f in FILES)
    print(f"\n  total {total:.2f} GB · {missing} file(s) still to download")
    return missing


def main() -> int:
    if "--check" in sys.argv:
        return 0 if report() == 0 else 1

    from huggingface_hub import hf_hub_download

    report()
    print("\nDownloading (resumes automatically if interrupted)…\n")
    for repo, filename, sub, gb, what in FILES:
        dest = target(sub, filename)
        if dest.exists():
            print(f"  ✓ already have {filename}")
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        print(f"  ↓ {filename}  ({gb:.2f} GB) — {what}")
        got = hf_hub_download(repo_id=repo, filename=filename,
                              local_dir=str(dest.parent))
        # hf_hub_download keeps the repo's internal path; flatten it if needed.
        got_path = Path(got)
        if got_path != dest:
            got_path.replace(dest)
        print(f"    → {dest}")

    print()
    return 0 if report() == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
