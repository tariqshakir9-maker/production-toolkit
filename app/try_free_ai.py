"""Try the free AI for real: set it up from nothing, then use it for each job the app gives it.

Run by the free-ai-test workflow on a clean Windows machine. Prints what the AI wrote so a person
(or Claude) can judge it; fails only if a step breaks.
"""
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ["TOOLKIT_ENGINE"] = "local"

from toolkit import claude_api, local_ai, review, subtitles as st  # noqa: E402
from toolkit.script_job import run_script_job  # noqa: E402
import pysubs2  # noqa: E402

out = Path("free_ai_out")
out.mkdir(exist_ok=True)
part = sys.argv[1] if len(sys.argv) > 1 else "all"    # setup, review, translate, script or all


def timed(label: str, t0: float) -> None:
    print(f"TIME {label}: {time.time() - t0:.0f} s", flush=True)
    t, local_ai.timings[:] = list(local_ai.timings), []
    if t:
        read, wrote = sum(x["read"] for x in t), sum(x["wrote"] for x in t)
        read_s, wrote_s = sum(x["read_s"] for x in t), sum(x["wrote_s"] for x in t)
        print(f"SPEED {label}: {len(t)} answer(s); read {read} tokens at {read / max(read_s, 0.01):.0f}/s, "
              f"wrote {wrote} tokens ({sum(x['chars'] for x in t)} characters) at {wrote / max(wrote_s, 0.01):.1f}/s; contexts {sorted({x['context'] for x in t})}; "
              f"model loading {sum(x['load_s'] for x in t):.0f} s", flush=True)


if part in ("setup", "all"):
    t0 = time.time()
    print(f"COMPUTER: {local_ai.ram_gb():.0f} GB memory, {os.cpu_count()} processors, NVIDIA {local_ai.nvidia()}")
    print(f"MODEL: {local_ai.model()}  CONTEXT LIMIT: {local_ai.context_limit()}  TO DOWNLOAD: {local_ai.download_gb()} GB")
    claude_api.prepare_local(lambda line: print("SETUP", line, flush=True))
    timed("setup", t0)
    engine_dir = local_ai.home() / "ollama"
    if engine_dir.is_dir():
        size = sum(p.stat().st_size for p in engine_dir.rglob("*") if p.is_file())
        print(f"ENGINE ON DISK: {size / 1e6:.0f} MB in {engine_dir}; folders: "
              f"{sorted(p.name for p in (engine_dir / 'lib' / 'ollama').iterdir() if p.is_dir())}")
    print("STATUS:", local_ai.status(), local_ai.url())

    t0 = time.time()
    print("HELLO:", claude_api.ask("Say hello in five words.", answer=64))
    timed("first answer (loads the model)", t0)

if part in ("review", "all"):
    # 1. review of a real machine-made subtitle file (first 50 subtitles)
    draft = pysubs2.load("examples/tears_of_steel/1_automatic_draft/tears_of_steel.en.srt")
    draft.events = draft.events[:50]
    draft.save(str(out / "draft.en.srt"))
    t0 = time.time()
    reviewed, changes = review.review_with_claude(str(out / "draft.en.srt"), str(out / "reviewed.en.srt"), "en",
                                                  cast="Thom, Celia, Barley, Vivacia")
    timed("review of 50 subtitles", t0)
    print(f"REVIEW: {len(changes)} change(s)")
    for c in changes:
        print("  ", c["number"], "|", c["before"].replace("\n", " / "), "=>", c["after"].replace("\n", " / "),
              "|", c["reason"], "| guess" if c["guess"] else "")

if part in ("translate", "all"):
    # 2. translation of 30 subtitles into Spanish, then the rules check
    final = pysubs2.load("examples/tears_of_steel/2_final/tears_of_steel.en.srt")
    final.events = final.events[:30]
    final.save(str(out / "final.en.srt"))
    t0 = time.time()
    ws = st.export_for_translation(str(out / "final.en.srt"), "es", str(out / "es.worksheet.json"))
    st.translate_with_claude(str(ws))
    es = st.import_translation(str(ws), str(out / "final.es.srt"))
    timed("translation of 30 subtitles", t0)
    qc = st.run_qc(str(es), "es", out_dir=str(out / "qc_es"), fix=True)
    left = [i for i in qc["remaining"] if i.severity == "error"]
    print(f"TRANSLATION: {len(left)} line(s) still break the Spanish rules after the automatic fixes")
    for src, tr in zip(final.events, pysubs2.load(str(qc["fixed"])).events):
        print("  ", src.plaintext.replace("\n", " / "), "=>", tr.plaintext.replace("\n", " / "))

if part in ("script", "all"):
    # 3. a whole script: breakdown check and coverage
    t0 = time.time()
    summary = run_script_job("samples/low_tide.pdf", str(out), log=lambda line: print("JOB", line, flush=True),
                             learn=False)
    timed("script job (breakdown check and coverage)", t0)
    folder = Path(summary["folder"])
    for name in ("Breakdown notes.txt", "Coverage.md"):
        f = folder / name
        print(f"==== {name} ====")
        print(f.read_text(encoding="utf-8") if f.is_file() else "(not written)")
    print("FILES:", json.dumps(summary["files"], indent=1))
    print("COVERAGE MISSING:", summary.get("coverage_missing") or "nothing")
if part in ("stop", "all"):
    local_ai.stop()
    print("FREE AI TEST DONE")
