#!/usr/bin/env python3
"""Convierte age-gender-recognition-retail-0013 (OpenVINO IR, Apache-2.0, Intel) a ONNX.

Por qué: OpenCV 5 no lee IR sin el plugin de OpenVINO. El modelo solo usa 6 tipos de capa
(Convolution, Add, ReLU, MaxPool, SoftMax, Const), así que se reescribe a ONNX con un
escritor protobuf mínimo (sin dependencias nuevas) y se ejecuta con onnxruntime, igual que YOLOX.

Uso:  python tools/ir_to_onnx_age_gender.py ENTRADA.xml ENTRADA.bin [SALIDA.onnx]
Salidas del ONNX:  age (edad/100)  y  prob [mujer, hombre]. Entrada: data 1x3x62x62, BGR 0-255.
"""
import struct
import sys
import xml.etree.ElementTree as ET
from pathlib import Path


def varint(n):
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        out.append(b | (0x80 if n else 0))
        if not n:
            return bytes(out)


def fld(num, wire, payload):
    return varint(num << 3 | wire) + payload


def s(num, text):                      # string / bytes / submensaje
    b = text.encode() if isinstance(text, str) else bytes(text)
    return fld(num, 2, varint(len(b)) + b)


def i(num, value):
    return fld(num, 0, varint(value))


def attr_ints(name, vals):
    return s(5, s(1, name) + b"".join(i(8, v) for v in vals) + i(20, 7))


def attr_int(name, v):
    return s(5, s(1, name) + i(3, v) + i(20, 2))


def node(op, ins, outs, name, attrs=b""):
    return s(1, b"".join(s(1, x) for x in ins) + b"".join(s(2, x) for x in outs) + s(3, name) + s(4, op) + attrs)


def tensor(name, dims, raw):
    return s(5, b"".join(i(1, d) for d in dims) + i(2, 1) + s(8, name) + s(9, raw))


def value_info(field, name, dims):
    shape = b"".join(s(1, i(1, d)) for d in dims)
    return s(field, s(1, name) + s(2, s(1, i(1, 1) + s(2, shape))))


def ints(txt):
    return [int(x) for x in txt.replace(" ", "").split(",")]


def convert(xml_path, bin_path, out_path):
    root = ET.parse(xml_path).getroot()
    blob = Path(bin_path).read_bytes()
    layers = {l.get("id"): l for l in root.find("layers")}
    src = {}                                           # (capa destino, puerto) -> (capa origen)
    for e in root.find("edges"):
        src[(e.get("to-layer"), e.get("to-port"))] = e.get("from-layer")
    name_of = lambda lid: "data" if layers[lid].get("type") == "Parameter" else "t" + lid
    nodes, inits, outputs = [], [], {}
    for lid, l in layers.items():
        t, d = l.get("type"), (l.find("data").attrib if l.find("data") is not None else {})
        ins = [name_of(src[(lid, str(p))]) for p in range(3) if (lid, str(p)) in src]
        out = name_of(lid)
        if t == "Const":
            shape = ints(d["shape"]); off, size = int(d["offset"]), int(d["size"])
            inits.append(tensor(out, shape, blob[off:off + size]))
        elif t == "Convolution":
            at = (attr_ints("strides", ints(d["strides"])) + attr_ints("dilations", ints(d["dilations"]))
                  + attr_ints("pads", ints(d["pads_begin"]) + ints(d["pads_end"])))
            nodes.append(node("Conv", ins, [out], lid, at))
        elif t == "Add":
            nodes.append(node("Add", ins, [out], lid))
        elif t == "ReLU":
            nodes.append(node("Relu", ins, [out], lid))
        elif t == "MaxPool":
            at = (attr_ints("kernel_shape", ints(d["kernel"])) + attr_ints("strides", ints(d["strides"]))
                  + attr_ints("pads", ints(d["pads_begin"]) + ints(d["pads_end"])) + attr_int("ceil_mode", 1))
            nodes.append(node("MaxPool", ins, [out], lid, at))
        elif t == "SoftMax":
            nodes.append(node("Softmax", ins, [out], lid, attr_int("axis", int(d["axis"]))))
        elif t == "Result":
            outputs[l.get("name")] = name_of(src[(lid, "0")])
        elif t != "Parameter":
            sys.exit(f"Capa no soportada: {t}")
    # renombra las salidas finales con Identity
    nodes.append(node("Identity", [outputs["fc3_a"]], ["age"], "out_age"))
    nodes.append(node("Identity", [outputs["prob/sink_port_0"]], ["prob"], "out_prob"))
    graph = (b"".join(nodes) + s(2, "age_gender") + b"".join(inits)
             + value_info(11, "data", [1, 3, 62, 62]) + value_info(12, "age", [1, 1, 1, 1]) + value_info(12, "prob", [1, 2, 1, 1]))
    model = i(1, 8) + s(2, "ir_to_onnx_age_gender") + s(7, graph) + s(8, s(1, "") + i(2, 13))
    Path(out_path).write_bytes(model)
    print(f"OK {out_path} ({len(model) / 1e6:.1f} MB)")


if __name__ == "__main__":
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    convert(sys.argv[1], sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else "age_gender_retail_0013.onnx")
