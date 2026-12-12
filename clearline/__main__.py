"""Clearline from the command line.

    python -m clearline think <file>
    python -m clearline upscale <file> -o <folder> [--auto] [--size 4k|1080p|2x|4x] [--passes 1|2]
                                  [--model natural|smooth] [--strength 1.0] [--denoise 0|1|2] [--deblock]
                                  [--deflicker] [--deinterlace] [--deband] [--grain 0|1|2]
                                  [--deliver prores|h264|h265|png|tiff] [--engine local|cloud]
    python -m clearline preview <file> -o before-after.png [--at SECONDS] [--auto]
    python -m clearline gui
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import APP_NAME, __version__


def _plan_from(args, path: str):
    """The plan: the thinking tool's when --auto (or nothing given), then any settings given on top."""
    from .engine import Plan
    findings = None
    plan = Plan()
    if args.auto:
        from .brain import think
        t = think(path)
        print(t["summary"])
        plan, findings = t["plan"], t["findings"]
    elif Path(path).suffix.lower() in (".png", ".jpg", ".jpeg", ".tif", ".tiff", ".webp", ".bmp"):
        plan.deliver = "png"
    quality = {1: "fast", 2: "best"}.get(args.passes)
    for field, value in (("size", args.size), ("quality", quality), ("model", args.model),
                         ("ai_strength", args.strength), ("denoise", args.denoise), ("grain", args.grain),
                         ("deliver", getattr(args, "deliver", None)), ("engine", getattr(args, "engine", None)),
                         ("cloud_model", getattr(args, "cloud_model", None))):
        if value is not None:
            setattr(plan, field, value)
    for flag in ("deblock", "deflicker", "deinterlace", "deband"):
        if getattr(args, flag, False):
            setattr(plan, flag, True)
    if getattr(args, "no_steady", False):
        plan.steady = False
    return plan, findings


def _add_plan_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--auto", action="store_true", help="let the thinking tool choose (flags given still win)")
    p.add_argument("--size", choices=["4k", "1080p", "2x", "4x"])
    p.add_argument("--passes", type=int, choices=[1, 2], help="times the AI model runs (2 only matters when "
                   "the picture grows more than 2.4 times)")
    p.add_argument("--model", choices=["natural", "smooth"])
    p.add_argument("--strength", type=float, help="AI strength 0..1 (default 1.0)")
    p.add_argument("--denoise", type=int, choices=[0, 1, 2])
    p.add_argument("--deblock", action="store_true")
    p.add_argument("--deflicker", action="store_true")
    p.add_argument("--deinterlace", action="store_true")
    p.add_argument("--deband", action="store_true", help="smooth colour banding")
    p.add_argument("--no-steady", dest="no_steady", action="store_true",
                   help="video: do not calm shimmer (each frame is then made on its own)")
    p.add_argument("--grain", type=int, choices=[0, 1, 2])


def _progress_printer():
    def show(part: float, detail: str) -> None:
        sys.stderr.write(f"\r  {part * 100:5.1f}%  {detail[:70]:<70}")
        sys.stderr.flush()
    return show


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m clearline", description=f"{APP_NAME} {__version__}: "
                                 "clean up and upscale video and pictures to 4K.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("think", help="look at a clip and say what it needs")
    p.add_argument("file")
    p = sub.add_parser("upscale", help="clean up and upscale a clip or picture")
    p.add_argument("file")
    p.add_argument("-o", "--out", required=True, help="results folder")
    _add_plan_args(p)
    p.add_argument("--deliver", choices=["prores", "h264", "h265", "png", "tiff"])
    p.add_argument("--engine", choices=["local", "cloud"])
    p.add_argument("--cloud-model", dest="cloud_model")
    p = sub.add_parser("preview", help="save a before/after picture of one frame")
    p.add_argument("file")
    p.add_argument("-o", "--out", required=True, help="picture to write (.png)")
    p.add_argument("--at", type=float, help="seconds into the clip (default: the middle)")
    _add_plan_args(p)
    sub.add_parser("gui", help="open the window")
    args = ap.parse_args(argv)

    try:
        if args.cmd == "gui":
            from . import gui
            gui.main()
            gui.leave()      # ends the process here: a preview thread may still be inside the model
        if args.cmd == "think":
            return _think(args.file)
        if args.cmd == "preview":
            return _preview(args)
        return _upscale(args)
    except KeyboardInterrupt:
        print("\nStopped.")
        return 130
    except Exception as e:  # plain-English errors from the engine
        print(f"\n{APP_NAME}: {e}", file=sys.stderr)
        return 1


def _think(path: str) -> int:
    from .brain import think
    t = think(path)
    f = t["findings"]
    print(t["summary"])
    print()
    print("Why:")
    for r in t["reasons"]:
        print(f"  - {r}")
    print()
    print("What it saw:")
    for n in f["notes"]:
        print(f"  - {n}")
    keys = ("noise", "blockiness", "flicker", "sharpness", "banding", "dark", "ai_generated", "interlaced")
    print("  " + ", ".join(f"{k} {f[k]:.2f}" if isinstance(f[k], float) else f"{k} {f[k]}" for k in keys))
    print(f"Confidence {t['confidence']:.0%}" + (f", learned from {t['learned_from']} similar clips"
                                                if t["learned_from"] else ""))
    return 0


def _upscale(args) -> int:
    plan, findings = _plan_from(args, args.file)
    if plan.engine == "cloud":
        from . import cloud  # optional; only with a fal.ai key
        result = cloud.upscale(args.file, plan, args.out, log=print, progress=_progress_printer(), cancel=None)
    else:
        from .engine import run
        result = run(args.file, plan, args.out, log=lambda s: print(("\r" + " " * 80 + "\r") + s),
                     progress=_progress_printer(), findings=findings)
    print(f"{result['output']}\n{result['width']}x{result['height']}, {result['frames']} frame(s), "
          f"{result['seconds']} s on the {result['provider']}")
    return 0


def _preview(args) -> int:
    from PIL import Image

    from .engine import preview
    plan, _ = _plan_from(args, args.file)
    before, after = preview(args.file, plan, at=args.at)
    w, h = before.size
    gap = max(8, w // 200)
    side = Image.new("RGB", (w * 2 + gap, h), (12, 14, 24))
    side.paste(before, (0, 0))
    side.paste(after, (w + gap, 0))
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    side.save(args.out)
    print(f"{args.out}: before (left) and after (right), {w}x{h} each")
    return 0


if __name__ == "__main__":
    sys.exit(main())
