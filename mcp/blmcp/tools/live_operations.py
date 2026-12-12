# SPDX-License-Identifier: GPL-3.0-or-later
"""Compact live queries and batched operations."""
from collections import OrderedDict
from threading import Lock
from uuid import uuid4

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

from blmcp.tools_helpers.connection import send_code

_LOCK = Lock()
_HISTORY = OrderedDict()
_CONTEXT = """
import bpy
c = bpy.context
result = dict(scene=c.scene.name, mode=c.mode, count=len(c.scene.objects),
              active=c.object.name if c.object else None,
              selected_count=len(c.selected_objects))
"""


def register(mcp: FastMCP) -> None:
    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
    def get_scene_brief(limit: int = 10) -> dict[str, object]:
        """Live context and up to 100 selected names without the hierarchy."""
        if not 0 <= limit <= 100:
            raise ValueError("limit must be 0..100")
        code = _CONTEXT + \
            f"result['selected']=[o.name for o in c.selected_objects[:{limit}]]"
        return send_code(code, strict_json=True)

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
    def get_scene_delta(previous: str = "", prefix: str = "", object_type: str = "",
                        offset: int = 0, limit: int = 50) -> dict[str, object]:
        """Omit previous for a baseline, then compare its token. Tracks names, type, data name,
        parent, world matrix, visibility and selection. Filter by prefix/type.
        Pages recompute against the same previous token. Last 16 snapshots retained."""
        if offset < 0 or not 1 <= limit <= 200:
            raise ValueError("offset >= 0 and limit 1..200 required")
        with _LOCK:
            old = _HISTORY.get(previous)
        if previous and old is None:
            raise ValueError(
                "Expired or unknown token. Request a new baseline.")
        code = _CONTEXT + f"prefix={prefix!r}\nkind={object_type!r}\n" + """
result['scope']=[bpy.data.filepath,c.scene.session_uid,c.view_layer.name,prefix,kind]
result['rows']={o.name:[o.type,o.data.name if o.data else None,
    o.parent.name if o.parent else None, list(map(list,o.matrix_world)),
    o.visible_get(),o.select_get()] for o in c.scene.objects
    if o.name.startswith(prefix) and (not kind or o.type==kind)}
"""
        response = send_code(code, strict_json=True)
        if response.get("status") != "ok":
            return response
        data = response["result"]
        scope, rows = data.pop("scope"), data.pop("rows")
        if old and old[0] != scope:
            raise ValueError(
                "Scene, view layer or filters changed. Request a new baseline.")
        changes = []
        if old:
            before = old[1]
            changes = [(name, "removed" if name not in rows else
                        "added" if name not in before else "changed")
                       for name in sorted(rows.keys() | before.keys()) if rows.get(name) != before.get(name)]
        token = uuid4().hex
        with _LOCK:
            _HISTORY[token] = (scope, rows)
            if len(_HISTORY) > 16:
                _HISTORY.popitem(last=False)
        return dict(data, token=token, matched=len(rows), total=len(changes),
                    changes=changes[offset:offset + limit])

    @mcp.tool(annotations=ToolAnnotations(destructiveHint=True))
    def execute_blender_batch(steps: list[str]) -> dict[str, object]:
        """Run 1..32 trusted synchronous Python snippets in one shared live scope.
        Set result per step. Errors stop execution without rolling back earlier edits."""
        if not 1 <= len(steps) <= 32:
            raise ValueError("Expected 1..32 steps")
        parts = ["_batch_outputs = []"]
        for step in steps:
            compile(step, "<batch step>", "exec")
            parts.extend(
                ["result = {}", step, "_batch_outputs.append(result)"])
        parts.append("result = dict(outputs=_batch_outputs)")
        return send_code("\n".join(parts), strict_json=False)
