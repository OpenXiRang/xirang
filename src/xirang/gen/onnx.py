"""Pure-Python ONNX protobuf wire decoder and JSON GraphIr loader (zero external protobuf dependency)."""
from __future__ import annotations

import json
import pathlib
import struct
from typing import Any

from xirang.core.npu import GraphIr, OpNode, TensorDef

_ONNX_DTYPE = {
    1: "fp32",
    2: "uint8",
    3: "int8",
    5: "int16",
    6: "int32",
    7: "int64",
    10: "fp16",
    16: "bfp16",
}


def _decode_varint(buf: bytes, pos: int) -> tuple[int, int]:
    shift = 0
    val = 0
    while True:
        if pos >= len(buf):
            raise ValueError("truncated protobuf varint")
        b = buf[pos]
        pos += 1
        val |= (b & 0x7F) << shift
        if not (b & 0x80):
            return val, pos
        shift += 7
        if shift > 70:
            raise ValueError("varint overflow")


def _encode_varint(val: int) -> bytes:
    if val < 0:
        val &= (1 << 64) - 1
    out = bytearray()
    while True:
        b = val & 0x7F
        val >>= 7
        if val:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def _encode_field(field_no: int, wire_type: int, payload: bytes) -> bytes:
    tag = _encode_varint((field_no << 3) | wire_type)
    if wire_type == 2:
        return tag + _encode_varint(len(payload)) + payload
    return tag + payload


def _iter_fields(buf: bytes):
    pos = 0
    end = len(buf)
    while pos < end:
        tag, pos = _decode_varint(buf, pos)
        field_no = tag >> 3
        wire_type = tag & 0x7
        if wire_type == 0:
            val, pos = _decode_varint(buf, pos)
            yield field_no, wire_type, val
        elif wire_type == 1:
            yield field_no, wire_type, buf[pos : pos + 8]
            pos += 8
        elif wire_type == 2:
            ln, pos = _decode_varint(buf, pos)
            yield field_no, wire_type, buf[pos : pos + ln]
            pos += ln
        elif wire_type == 5:
            yield field_no, wire_type, buf[pos : pos + 4]
            pos += 4
        else:
            raise ValueError(f"unsupported protobuf wire type {wire_type}")


def _parse_attr(raw: bytes) -> tuple[str, Any]:
    name = ""
    fval: float | None = None
    ival: int | None = None
    sval: str | None = None
    ints: list[int] = []
    atype = 0
    for fno, wt, val in _iter_fields(raw):
        if fno == 1 and wt == 2:
            name = val.decode("utf-8", errors="replace")
        elif fno == 2 and wt == 5:
            fval = struct.unpack("<f", val)[0]
        elif fno == 3 and wt == 0:
            ival = val - (1 << 64) if val >= (1 << 63) else val
        elif fno == 4 and wt == 2:
            sval = val.decode("utf-8", errors="replace")
        elif fno == 7 and wt == 0:
            ints.append(val - (1 << 64) if val >= (1 << 63) else val)
        elif fno == 7 and wt == 2:
            p = 0
            while p < len(val):
                v, p = _decode_varint(val, p)
                ints.append(v - (1 << 64) if v >= (1 << 63) else v)
        elif fno == 20 and wt == 0:
            atype = int(val)
    if atype == 7 or ints:
        return name, ints
    if atype == 1 and fval is not None:
        return name, fval
    if atype == 3 and sval is not None:
        return name, sval
    if ival is not None:
        return name, ival
    if fval is not None:
        return name, fval
    if sval is not None:
        return name, sval
    return name, 0


def _parse_node(raw: bytes, idx: int) -> OpNode:
    ins: list[str] = []
    outs: list[str] = []
    name = f"node_{idx}"
    op_type = ""
    attrs: dict[str, Any] = {}
    for fno, wt, val in _iter_fields(raw):
        if fno == 1 and wt == 2:
            ins.append(val.decode("utf-8"))
        elif fno == 2 and wt == 2:
            outs.append(val.decode("utf-8"))
        elif fno == 3 and wt == 2:
            name = val.decode("utf-8")
        elif fno == 4 and wt == 2:
            op_type = val.decode("utf-8")
        elif fno == 5 and wt == 2:
            ak, av = _parse_attr(val)
            attrs[ak] = av
    return OpNode(name=name, op_type=op_type, inputs=tuple(ins), outputs=tuple(outs), attrs=attrs)


def _parse_tensor_proto(raw: bytes) -> TensorDef:
    dims: list[int] = []
    dtype = "int8"
    name = ""
    for fno, wt, val in _iter_fields(raw):
        if fno == 1 and wt == 0:
            dims.append(int(val))
        elif fno == 1 and wt == 2:
            p = 0
            while p < len(val):
                v, p = _decode_varint(val, p)
                dims.append(int(v))
        elif fno == 2 and wt == 0:
            dtype = _ONNX_DTYPE.get(int(val), "int8")
        elif fno == 8 and wt == 2:
            name = val.decode("utf-8")
    return TensorDef(name=name, shape=tuple(dims or [1]), dtype=dtype, is_weight=True)


def _parse_value_info(raw: bytes) -> TensorDef:
    name = ""
    dims: list[int] = []
    dtype = "int8"
    for fno, wt, val in _iter_fields(raw):
        if fno == 1 and wt == 2:
            name = val.decode("utf-8")
        elif fno == 2 and wt == 2:
            # TypeProto -> field 1 tensor_type
            for tfno, twt, tval in _iter_fields(val):
                if tfno == 1 and twt == 2:
                    for efno, ewt, eval_ in _iter_fields(tval):
                        if efno == 1 and ewt == 0:
                            dtype = _ONNX_DTYPE.get(int(eval_), "int8")
                        elif efno == 2 and ewt == 2:
                            # TensorShapeProto -> repeated dim (field 1)
                            for dfno, dwt, dval in _iter_fields(eval_):
                                if dfno == 1 and dwt == 2:
                                    for xf, xw, xv in _iter_fields(dval):
                                        if xf == 1 and xw == 0:
                                            dims.append(int(xv))
    return TensorDef(name=name, shape=tuple(dims or [1]), dtype=dtype, is_weight=False)


def decode_onnx(raw: bytes) -> GraphIr:
    """Decode a binary ONNX ModelProto directly into canonical OpenXiRang GraphIr."""
    graph_raw = b""
    for fno, wt, val in _iter_fields(raw):
        if fno == 7 and wt == 2:
            graph_raw = val
            break
    if not graph_raw:
        raise ValueError("ONNX ModelProto missing field 7 (graph)")

    gname = "onnx_graph"
    nodes: list[OpNode] = []
    tensors: dict[str, TensorDef] = {}
    inputs: list[str] = []
    outputs: list[str] = []

    for fno, wt, val in _iter_fields(graph_raw):
        if fno == 1 and wt == 2:
            nodes.append(_parse_node(val, len(nodes)))
        elif fno == 2 and wt == 2:
            gname = val.decode("utf-8")
        elif fno == 5 and wt == 2:
            td = _parse_tensor_proto(val)
            tensors[td.name] = td
        elif fno == 11 and wt == 2:
            td = _parse_value_info(val)
            if td.name not in tensors:
                tensors[td.name] = td
                inputs.append(td.name)
        elif fno == 12 and wt == 2:
            td = _parse_value_info(val)
            tensors.setdefault(td.name, td)
            outputs.append(td.name)

    for nd in nodes:
        for nm in (*nd.inputs, *nd.outputs):
            if nm and nm not in tensors:
                tensors[nm] = TensorDef(name=nm, shape=(4, 4), dtype="int8", is_weight=False)

    return GraphIr(
        name=gname,
        tensors=tensors,
        nodes=tuple(nodes),
        inputs=tuple(inputs),
        outputs=tuple(outputs),
    )


def encode_onnx(graph: GraphIr) -> bytes:
    """Encode a canonical GraphIr into standard ONNX ModelProto protobuf wire bytes."""
    dtype_inv = {v: k for k, v in _ONNX_DTYPE.items()}
    g_parts: list[bytes] = []
    g_parts.append(_encode_field(2, 2, graph.name.encode("utf-8")))

    for nd in graph.nodes:
        n_parts: list[bytes] = []
        for i_nm in nd.inputs:
            n_parts.append(_encode_field(1, 2, i_nm.encode("utf-8")))
        for o_nm in nd.outputs:
            n_parts.append(_encode_field(2, 2, o_nm.encode("utf-8")))
        n_parts.append(_encode_field(3, 2, nd.name.encode("utf-8")))
        n_parts.append(_encode_field(4, 2, nd.op_type.encode("utf-8")))
        for ak, av in nd.attrs.items():
            a_parts = [_encode_field(1, 2, ak.encode("utf-8"))]
            if isinstance(av, (list, tuple)):
                a_parts.append(_encode_field(20, 0, _encode_varint(7)))
                for x in av:
                    a_parts.append(_encode_field(7, 0, _encode_varint(int(x))))
            elif isinstance(av, float):
                a_parts.append(_encode_field(20, 0, _encode_varint(1)))
                a_parts.append(_encode_field(2, 5, struct.pack("<f", av)))
            elif isinstance(av, str):
                a_parts.append(_encode_field(20, 0, _encode_varint(3)))
                a_parts.append(_encode_field(4, 2, av.encode("utf-8")))
            else:
                a_parts.append(_encode_field(20, 0, _encode_varint(2)))
                a_parts.append(_encode_field(3, 0, _encode_varint(int(av))))
            n_parts.append(_encode_field(5, 2, b"".join(a_parts)))
        g_parts.append(_encode_field(1, 2, b"".join(n_parts)))

    def _enc_val_info(td: TensorDef) -> bytes:
        dt = dtype_inv.get(td.dtype, 3)
        dims_b = b"".join(_encode_field(1, 2, _encode_field(1, 0, _encode_varint(d))) for d in td.shape)
        tt = _encode_field(1, 0, _encode_varint(dt)) + _encode_field(2, 2, dims_b)
        tp = _encode_field(1, 2, tt)
        return _encode_field(1, 2, td.name.encode("utf-8")) + _encode_field(2, 2, tp)

    for td in graph.tensors.values():
        if td.is_weight:
            dt = dtype_inv.get(td.dtype, 3)
            t_parts = [_encode_field(1, 0, _encode_varint(d)) for d in td.shape]
            t_parts.append(_encode_field(2, 0, _encode_varint(dt)))
            t_parts.append(_encode_field(8, 2, td.name.encode("utf-8")))
            g_parts.append(_encode_field(5, 2, b"".join(t_parts)))

    for nm in graph.inputs:
        if nm in graph.tensors:
            g_parts.append(_encode_field(11, 2, _enc_val_info(graph.tensors[nm])))
    for nm in graph.outputs:
        if nm in graph.tensors:
            g_parts.append(_encode_field(12, 2, _enc_val_info(graph.tensors[nm])))

    m_parts = [
        _encode_field(1, 0, _encode_varint(10)),  # ir_version = 10
        _encode_field(7, 2, b"".join(g_parts)),
    ]
    return b"".join(m_parts)


def load_graph(path: pathlib.Path | str) -> GraphIr:
    """Load either a binary .onnx file or a JSON GraphIr file."""
    p = pathlib.Path(path)
    raw = p.read_bytes()
    if p.suffix.lower() == ".json" or raw.lstrip().startswith(b"{"):
        doc = json.loads(raw.decode("utf-8"))
        tensors = {
            t["name"]: TensorDef(
                name=t["name"],
                shape=tuple(int(d) for d in t.get("shape", [4, 4])),
                dtype=str(t.get("dtype", "int8")),
                is_weight=bool(t.get("is_weight", False)),
            )
            for t in doc.get("tensors", [])
        }
        nodes = tuple(
            OpNode(
                name=str(n.get("name", f"op_{idx}")),
                op_type=str(n["op_type"]),
                inputs=tuple(n.get("inputs", [])),
                outputs=tuple(n.get("outputs", [])),
                attrs=dict(n.get("attrs", {})),
            )
            for idx, n in enumerate(doc.get("nodes", []))
        )
        return GraphIr(
            name=str(doc.get("name", p.stem)),
            tensors=tensors,
            nodes=nodes,
            inputs=tuple(doc.get("inputs", [])),
            outputs=tuple(doc.get("outputs", [])),
        )
    return decode_onnx(raw)
