"""Tries Clearline's models on this machine's graphics devices and prints what works, how fast and how
exact it is (a developer's tool, run by the clearline-probe workflow on real Windows and Mac machines;
the app itself never runs it). Needs `pip install onnx onnxruntime numpy`.

    python app/probe/device_probe.py

It runs each shipped model on the processor and on every graphics option the machine offers, with one
fixed tile size, comparing the picture with the processor's. Name variants to try other forms of the
graph, built in memory: `explicit` (every Conv spells out its settings), `pooled` (the lock's two
averaging steps as AveragePool), `bare` (the network without Clearline's lock), or `all`.

What it showed on 2026-12-12 (GitHub's virtual M1, 3 cores): Core ML refused a Conv without explicit
pads; with them (how the files are built now) the whole model runs as one Core ML program, the picture
equal to the processor's, about 0.19 megapixels a second against 0.03 to 0.07 on the plain processor.
GitHub's Windows machines have no graphics card ("No devices detected"), so DirectML cannot be tried there.
"""
from __future__ import annotations

import json
import os
import platform
import sys
import tempfile
import time
from pathlib import Path

import numpy as np
import onnx
import onnxruntime as ort
from onnx import helper

MODEL_DIR = Path(__file__).resolve().parents[2] / "clearline" / "models"
MODELS = {"natural": ("natural_x2.onnx", 512), "smooth": ("smooth_x4.onnx", 384)}
CPU = "CPUExecutionProvider"


def _attr(node, name):
    return next((a for a in node.attribute if a.name == name), None)


def explicit(m: onnx.ModelProto) -> onnx.ModelProto:
    """Every Conv says its pads, strides, dilations and group (Core ML's converter wants them spelled out)."""
    for n in m.graph.node:
        if n.op_type == "Conv":
            for name, value in (("pads", [0, 0, 0, 0]), ("strides", [1, 1]), ("dilations", [1, 1]), ("group", 1)):
                if _attr(n, name) is None:
                    n.attribute.append(helper.make_attribute(name, value))
    return m


def pooled(m: onnx.ModelProto) -> onnx.ModelProto:
    """The lock's two averaging steps as AveragePool instead of Conv."""
    explicit(m)
    nodes = list(m.graph.node)
    for i, n in enumerate(nodes):
        if n.name in ("lock_shrink", "lock_soften"):
            k = list(_attr(n, "kernel_shape").ints)
            new = helper.make_node("AveragePool", [n.input[0]], list(n.output), name=n.name, kernel_shape=k,
                                   strides=list(_attr(n, "strides").ints), pads=list(_attr(n, "pads").ints),
                                   count_include_pad=1)
            nodes[i] = new
    del m.graph.node[:]
    m.graph.node.extend(nodes)
    return m


def bare(m: onnx.ModelProto) -> onnx.ModelProto:
    """The network alone: no lock, no strength (how fast the device is at the real work)."""
    explicit(m)
    keep = [n for n in m.graph.node if not n.name.startswith(("lock_", "mix_"))]
    del m.graph.node[:]
    m.graph.node.extend(keep)
    del m.graph.input[1:]
    del m.graph.output[:]
    m.graph.output.append(helper.make_tensor_value_info("net_out", onnx.TensorProto.FLOAT, [1, 3, "H", "W"]))
    return m


VARIANTS = {"shipped": lambda m: m, "explicit": explicit, "pooled": pooled, "bare": bare}


def session(path: str, provider: str, tile: int, options: dict | None = None, profile: bool = False):
    so = ort.SessionOptions()
    so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    so.log_severity_level = 3
    so.add_free_dimension_override_by_name("h", tile)
    so.add_free_dimension_override_by_name("w", tile)
    if profile:
        so.enable_profiling = True
        so.profile_file_prefix = os.path.join(tempfile.gettempdir(), "clearline_probe")
    if provider == "DmlExecutionProvider":
        so.enable_mem_pattern = False
        so.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    providers = [CPU] if provider == CPU else [(provider, options or {}), CPU]
    return ort.InferenceSession(path, so, providers=providers)


def feed_for(sess, x):
    names = [i.name for i in sess.get_inputs()]
    return {"image": x, **({"strength": np.ones(1, np.float32)} if "strength" in names else {})}


def where_nodes_ran(sess) -> dict:
    """How many graph nodes each provider ran (from the profile of the runs so far)."""
    try:
        prof = sess.end_profiling()
        events = json.loads(Path(prof).read_text(encoding="utf-8"))
        Path(prof).unlink(missing_ok=True)
    except Exception as e:  # noqa: BLE001
        return {"?": str(e)[:80]}
    seen: dict = {}
    for e in events:
        a = e.get("args") or {}
        if e.get("cat") == "Node" and a.get("provider") and e.get("name", "").endswith("_kernel_time"):
            seen[e["name"]] = a["provider"].replace("ExecutionProvider", "")
    out: dict = {}
    for p in seen.values():
        out[p] = out.get(p, 0) + 1
    return out


def timed(sess, x, runs: int = 3) -> tuple[float, float, np.ndarray]:
    feed = feed_for(sess, x)
    t0 = time.perf_counter()
    out = sess.run(None, feed)[0]
    first = time.perf_counter() - t0
    best = 1e9
    for _ in range(runs):
        t0 = time.perf_counter()
        out = sess.run(None, feed)[0]
        best = min(best, time.perf_counter() - t0)
    return first, best, out


def gpu_options() -> list[tuple[str, str, dict]]:
    avail = ort.get_available_providers()
    out: list[tuple[str, str, dict]] = []
    if "CoreMLExecutionProvider" in avail:
        for fmt in ("MLProgram", "NeuralNetwork"):
            for units in ("ALL", "CPUAndGPU", "CPUAndNeuralEngine", "CPUOnly"):
                out.append((f"CoreML {fmt} {units}", "CoreMLExecutionProvider",
                            {"ModelFormat": fmt, "MLComputeUnits": units, "RequireStaticInputShapes": "1"}))
    if "DmlExecutionProvider" in avail:
        out.append(("DirectML", "DmlExecutionProvider", {}))
        out.append(("DirectML device 1", "DmlExecutionProvider", {"device_id": "1"}))
    if "CUDAExecutionProvider" in avail:
        out.append(("CUDA", "CUDAExecutionProvider", {}))
    return out


def main() -> int:
    print(f"machine: {platform.platform()}, {platform.machine()}, {os.cpu_count()} cores, "
          f"onnxruntime {ort.__version__}, providers {ort.get_available_providers()}")
    asked = set(sys.argv[1:])
    wanted = set(VARIANTS) if "all" in asked else {"shipped"} | (asked & set(VARIANTS))
    models = (asked & set(MODELS)) or set(MODELS)
    rng = np.random.default_rng(0)
    results = []
    shipped_ref = None
    for model, (file, tile) in MODELS.items():
        x = rng.random((1, 3, tile, tile), dtype=np.float32)
        # a real picture is smooth; noise alone would hide small errors, so mix a gradient in
        yy, xx = np.mgrid[0:tile, 0:tile].astype(np.float32) / tile
        x = (0.25 * x + 0.75 * np.stack([yy, xx, (yy + xx) / 2])[None]).astype(np.float32)
        for vname, make in VARIANTS.items():
            if vname not in wanted or model not in models:
                continue
            m = make(onnx.load(str(MODEL_DIR / file)))
            try:
                onnx.checker.check_model(m)
            except Exception as e:  # noqa: BLE001
                print(f"{model}/{vname}: not a valid graph: {str(e)[:200]}")
                continue
            path = os.path.join(tempfile.gettempdir(), f"probe_{model}_{vname}.onnx")
            onnx.save(m, path)
            try:
                cpu = session(path, CPU, tile)
                _f, cpu_t, ref = timed(cpu, x, 1)
            except Exception as e:  # noqa: BLE001
                print(f"{model}/{vname}: processor failed: {str(e)[:300]}")
                continue
            mp = tile * tile / 1e6
            same = ""
            if vname == "shipped":
                shipped_ref = ref
            elif vname != "bare":
                same = f"  differs from shipped by at most {np.abs(ref - shipped_ref).max() * 255:.4f} levels"
            print(f"\n== {model}/{vname}  tile {tile}  processor {cpu_t * 1000:.0f} ms ({mp / cpu_t:.2f} MP/s){same}")
            for label, provider, opts in gpu_options():
                row = {"model": model, "variant": vname, "device": label, "tile": tile, "cpu_ms": round(cpu_t * 1000)}
                try:
                    t0 = time.perf_counter()
                    s = session(path, provider, tile, opts, profile=True)
                    made = time.perf_counter() - t0
                    if provider not in s.get_providers():
                        print(f"   {label:34s} not used (the session fell back to the processor)")
                        row["state"] = "fell back"
                        results.append(row)
                        continue
                    first, best, out = timed(s, x)
                    d = np.abs(out.astype(np.float64) - ref.astype(np.float64))
                    ran = where_nodes_ran(s)
                    row.update(state="ok", start_s=round(made + first, 2), ms=round(best * 1000),
                               mp_s=round(mp / best, 2), mean_err=float(d.mean()), max_err=float(d.max()), nodes=ran)
                    print(f"   {label:34s} {best * 1000:7.0f} ms ({mp / best:6.2f} MP/s, x{cpu_t / best:5.1f})  "
                          f"start {made + first:5.1f} s  error mean {d.mean() * 255:.3f} max {d.max() * 255:.2f} levels  "
                          f"nodes {ran}")
                except Exception as e:  # noqa: BLE001
                    row.update(state="failed", error=f"{type(e).__name__}: {str(e)[:500]}")
                    print(f"   {label:34s} FAILED {type(e).__name__}: {str(e)[:500]}")
                results.append(row)
    print("\nPROBE_JSON " + json.dumps(results))
    return 0


if __name__ == "__main__":
    sys.exit(main())
