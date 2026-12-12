"""Builds the model files Clearline ships (run by a developer, not by the app; needs `pip install onnx`).

    python clearline/models/build_models.py

Each shipped file is the original upscaling network plus two steps of Clearline's own, written into
the same graph so they run on the graphics card with the rest:

    ai       = network(image)
    locked   = ai + enlarge(soften(image - shrink(ai)))          the "source lock"
    upscaled = plain + strength * (locked - plain)               plain = image enlarged without any AI

shrink() averages every block of output pixels back onto the source pixel it came from, so the
difference is exactly what the network changed in the colours and brightness of the source; adding it
back (softened a little, so only tone and colour are locked and the new fine detail stays) keeps the
grade of the source: measured on film frames, the unlocked network drifted about 2% darker.
"strength" (0 to 1, the AI strength control) mixes the result with a plain enlargement of the source.

Every file takes "image" (1 x 3 x height x width, 0 to 1) and "strength" (one number) and gives "upscaled".

Sources (downloaded here, checked by SHA-256):
  natural_x2   2xNomosUni_span_multijpg by Philip Hofmann, CC BY 4.0
               https://github.com/Phhofm/models/releases/tag/2xNomosUni_span_multijpg
  smooth_x4    Real-ESRGAN realesr-general-x4v3 by Xintao Wang et al., BSD 3-Clause
               (the ONNX export published by Qualcomm AI Hub, v0.68.0)
"""
from __future__ import annotations

import hashlib
import io
import urllib.request
import zipfile
from pathlib import Path

import numpy as np
import onnx
from onnx import TensorProto, helper, numpy_helper

HERE = Path(__file__).resolve().parent
SOURCES = {
    "natural_x2": {
        "url": "https://github.com/Phhofm/models/releases/download/2xNomosUni_span_multijpg/"
               "2xNomosUni_span_multijpg_fp32_opset17.onnx",
        "sha256": "4c088922fcb40584a95a1b98009e3042a61ada46f237a9e72e8a2ed127832004", "scale": 2, "soften": 1},
    "smooth_x4": {
        "url": "https://qaihub-public-assets.s3.us-west-2.amazonaws.com/qai-hub-models/models/"
               "real_esrgan_general_x4v3/releases/v0.68.0/real_esrgan_general_x4v3-onnx-float.zip",
        "sha256": "b9201fd659b77335fcd746bde63d30a989c86a6f479744127a7678df806682c5", "scale": 4, "soften": 3},
}


def fetch(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=120) as r:
        return r.read()


def load(name: str, src: dict) -> onnx.ModelProto:
    data = fetch(src["url"])
    digest = hashlib.sha256(data).hexdigest()
    print(f"{name}: {len(data) / 1e6:.1f} MB, sha256 {digest}")
    if src["sha256"] and digest != src["sha256"]:
        raise SystemExit(f"{name}: the download is not the file this script was written for")
    if src["url"].endswith(".zip"):          # the graph and its weights are separate files inside
        tmp = HERE / "_tmp"
        tmp.mkdir(exist_ok=True)
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            for n in z.namelist():
                if n.endswith((".onnx", ".data")):
                    (tmp / Path(n).name).write_bytes(z.read(n))
        m = onnx.load(str(next(tmp.glob("*.onnx"))))       # pulls the weights in
        for f in tmp.iterdir():
            f.unlink()
        tmp.rmdir()
        return m
    return onnx.load_from_string(data)


def lock(m: onnx.ModelProto, scale: int, soften: int) -> onnx.ModelProto:
    """Add the source lock and the strength mix to the graph; inputs "image" and "strength", output
    "upscaled", any height and width."""
    g = m.graph
    old_in, old_out = g.input[0].name, g.output[0].name
    for node in g.node:                      # rename the ends so every shipped model looks the same
        for i, n in enumerate(node.input):
            if n == old_in:
                node.input[i] = "image"
        for i, n in enumerate(node.output):
            if n == old_out:
                node.output[i] = "net_out"
    k = 2 * soften + 1
    shrink_w = np.zeros((3, 1, scale, scale), np.float32) + 1 / scale ** 2
    soft_w = np.zeros((3, 1, k, k), np.float32) + 1 / k ** 2
    g.initializer.extend([numpy_helper.from_array(shrink_w, "lock_shrink_w"),
                          numpy_helper.from_array(soft_w, "lock_soft_w"),
                          numpy_helper.from_array(np.array([1, 1, scale, scale], np.float32), "lock_scales")])
    g.node.extend([
        helper.make_node("Conv", ["net_out", "lock_shrink_w"], ["lock_small"], group=3,
                         kernel_shape=[scale, scale], strides=[scale, scale], pads=[0, 0, 0, 0], dilations=[1, 1],
                         name="lock_shrink"),
        helper.make_node("Sub", ["image", "lock_small"], ["lock_diff"], name="lock_sub"),
        helper.make_node("Conv", ["lock_diff", "lock_soft_w"], ["lock_soft"], group=3, kernel_shape=[k, k],
                         strides=[1, 1], pads=[soften] * 4, dilations=[1, 1], name="lock_soften"),
        helper.make_node("Resize", ["lock_soft", "", "lock_scales"], ["lock_up"], mode="linear",
                         coordinate_transformation_mode="half_pixel", name="lock_enlarge"),
        helper.make_node("Add", ["net_out", "lock_up"], ["locked"], name="lock_add"),
        helper.make_node("Resize", ["image", "", "lock_scales"], ["plain"], mode="linear",
                         coordinate_transformation_mode="half_pixel", name="mix_plain"),
        helper.make_node("Sub", ["locked", "plain"], ["mix_detail"], name="mix_sub"),
        helper.make_node("Mul", ["mix_detail", "strength"], ["mix_scaled"], name="mix_mul"),
        helper.make_node("Add", ["plain", "mix_scaled"], ["upscaled"], name="mix_add"),
    ])
    # Apple's Core ML refuses a Conv that leaves its pads, strides, dilations or group unsaid ("Required
    # param 'pad' is missing", seen on a real Mac 2026-12-12; the processor then did the work, several times
    # slower). So every Conv in the file says all four.
    for node in g.node:
        if node.op_type == "Conv":
            said = {a.name for a in node.attribute}
            for name, value in (("pads", [0, 0, 0, 0]), ("strides", [1, 1]), ("dilations", [1, 1]), ("group", 1)):
                if name not in said:
                    node.attribute.append(helper.make_attribute(name, value))
    del g.input[:], g.output[:], g.value_info[:]
    g.input.append(helper.make_tensor_value_info("image", TensorProto.FLOAT, [1, 3, "h", "w"]))
    g.input.append(helper.make_tensor_value_info("strength", TensorProto.FLOAT, [1]))
    g.output.append(helper.make_tensor_value_info("upscaled", TensorProto.FLOAT, [1, 3, "H", "W"]))
    onnx.checker.check_model(m)
    return m


def main() -> None:
    for name, src in SOURCES.items():
        m = lock(load(name, src), src["scale"], src["soften"])
        out = HERE / f"{name}.onnx"
        onnx.save(m, str(out))               # one file, weights inside
        print(f"  -> {out.name} {out.stat().st_size / 1e6:.2f} MB, opset {m.opset_import[0].version}")


if __name__ == "__main__":
    main()
