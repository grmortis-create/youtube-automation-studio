"""Convert a ComfyUI UI graph into the API format the /prompt endpoint accepts.

ComfyUI saves two different shapes. What you export from the canvas is a *UI
graph*: nodes with positions, links as a flat list, and widget values stored
positionally. What `POST /prompt` accepts is the *API format*: a flat map of
node id to `{class_type, inputs}` with every input addressed by name.

Positional widget values are the catch — the mapping from position to name lives
in the node definition, not the graph. So this asks a running ComfyUI for
`/object_info` and uses the real definitions rather than guessing an order that
silently breaks when a node gains an input.

Run:  python -m scripts.comfy_graph_to_api <graph.json> <out_api.json> [--url http://127.0.0.1:8188]
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import httpx

DEFAULT_URL = "http://127.0.0.1:8188"


def fetch_object_info(base: str) -> dict:
    with httpx.Client(timeout=30) as c:
        r = c.get(f"{base.rstrip('/')}/object_info")
        r.raise_for_status()
        return r.json()


def widget_names(defn: dict) -> list[str]:
    """Input names that are widgets (i.e. carry a literal value), in order.

    ComfyUI lists required inputs first, then optional. An entry whose type is a
    list (a dropdown) or a known primitive is a widget; anything else is a socket
    that must be filled by a link.
    """
    names: list[str] = []
    inputs = defn.get("input", {})
    for section in ("required", "optional"):
        for name, spec in (inputs.get(section) or {}).items():
            if not isinstance(spec, (list, tuple)) or not spec:
                continue
            kind = spec[0]
            if isinstance(kind, list):          # dropdown of choices
                names.append(name)
            elif kind in ("INT", "FLOAT", "STRING", "BOOLEAN", "COMBO"):
                names.append(name)
    return names


def convert(graph: dict, object_info: dict) -> dict:
    # link id -> (origin_node_id, origin_slot)
    links: dict[int, tuple[str, int]] = {}
    for link in graph.get("links") or []:
        # [link_id, origin_node, origin_slot, target_node, target_slot, type]
        if isinstance(link, (list, tuple)) and len(link) >= 5:
            links[int(link[0])] = (str(link[1]), int(link[2]))

    api: dict[str, dict] = {}
    problems: list[str] = []

    for node in graph.get("nodes") or []:
        ntype = node.get("type")
        nid = str(node.get("id"))
        if not ntype or node.get("mode") in (2, 4):    # muted / bypassed
            continue
        defn = object_info.get(ntype)
        if defn is None:
            problems.append(f"node {nid}: ComfyUI does not know '{ntype}'")
            continue

        inputs: dict = {}

        # 1. linked sockets, by the name the graph gives them
        for slot in node.get("inputs") or []:
            link_id = slot.get("link")
            if link_id is None:
                continue
            src = links.get(int(link_id))
            if src is None:
                problems.append(f"node {nid}: input '{slot.get('name')}' has a dangling link")
                continue
            inputs[slot["name"]] = [src[0], src[1]]

        # 2. widget values, matched to the definition's widget names in order,
        #    skipping any that a link already filled
        values = list(node.get("widgets_values") or [])
        if isinstance(node.get("widgets_values"), dict):
            inputs.update(node["widgets_values"])
            values = []
        wnames = [n for n in widget_names(defn) if n not in inputs]
        for name, value in zip(wnames, values):
            inputs[name] = value

        api[nid] = {"class_type": ntype, "inputs": inputs,
                    "_meta": {"title": node.get("title") or ntype}}

    if problems:
        for p in problems:
            print(f"  ! {p}", file=sys.stderr)
    return api


def main() -> int:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    url = DEFAULT_URL
    for a in sys.argv[1:]:
        if a.startswith("--url"):
            url = a.split("=", 1)[1] if "=" in a else DEFAULT_URL
    if len(args) < 2:
        print(__doc__)
        return 2
    src, dst = Path(args[0]), Path(args[1])

    graph = json.loads(src.read_text(encoding="utf-8"))
    if all(k.isdigit() for k in graph):
        print(f"{src.name} is already in API format")
        dst.write_text(json.dumps(graph, indent=1), encoding="utf-8")
        return 0

    try:
        info = fetch_object_info(url)
    except httpx.HTTPError as e:
        print(f"cannot reach ComfyUI at {url}: {e}\n"
              "Start it first — the node definitions are what make this exact.",
              file=sys.stderr)
        return 1

    api = convert(graph, info)
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_text(json.dumps(api, indent=1), encoding="utf-8")
    print(f"wrote {dst} — {len(api)} nodes")
    for nid, n in sorted(api.items(), key=lambda kv: int(kv[0])):
        lit = {k: v for k, v in n["inputs"].items() if not isinstance(v, list)}
        print(f"  {nid:>3} {n['class_type']:26s} {str(lit)[:90]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
