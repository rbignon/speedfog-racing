"""Layer computation from seed graph data."""

from collections.abc import Mapping
from typing import Any

# Stands in for an unvisited destination's name in zone_update, so the
# server alone decides what the overlay may name.
UNDISCOVERED_EXIT_NAME = "???"


def _format_zone_name(zone_id: str) -> str:
    """Convert zone_id like 'volcano_drawingroom' to 'Volcano Drawingroom'."""
    return zone_id.replace("_", " ").title()


def get_layer_for_node(node_id: str, graph_json: dict[str, Any]) -> int:
    """Get layer for a node_id from graph_json nodes.

    Returns 0 if node not found or if layer key is missing.
    """
    nodes: dict[str, Any] = graph_json.get("nodes", {})
    node_data = nodes.get(node_id, {})
    if isinstance(node_data, dict):
        layer = node_data.get("layer", 0)
        return int(layer) if isinstance(layer, int | float) else 0
    return 0


def get_display_name_for_node(node_id: str | None, graph_json: dict[str, Any] | None) -> str:
    """Display name of a node, falling back to its id (or "unknown zone")."""
    if not node_id:
        return "unknown zone"
    nodes: dict[str, Any] = (graph_json or {}).get("nodes", {})
    node_data = nodes.get(node_id)
    if isinstance(node_data, dict):
        name = node_data.get("display_name")
        if isinstance(name, str) and name:
            return name
    return node_id


def boss_names(node: Mapping[str, Any]) -> list[str]:
    """The boss(es) actually fought in a graph node, one entry per arena phase:
    its ``randomized_bosses``, else its ``boss_name``, else none."""
    randomized = node.get("randomized_bosses")
    bosses = (
        [b for b in randomized if isinstance(b, str) and b] if isinstance(randomized, list) else []
    )
    if not bosses:
        boss_name = node.get("boss_name")
        if isinstance(boss_name, str) and boss_name:
            bosses = [boss_name]
    return bosses


def get_start_node(graph_json: dict[str, Any]) -> str | None:
    """Find the start node (type == "start") in graph_json.

    Returns the node_id or None if not found.
    Falls back to the top-level ``start_node`` key if no node has type "start".
    """
    nodes: dict[str, Any] = graph_json.get("nodes", {})
    for node_id, node_data in nodes.items():
        if isinstance(node_data, dict) and node_data.get("type") == "start":
            return node_id
    # Fallback: top-level start_node key
    fallback = graph_json.get("start_node")
    if isinstance(fallback, str) and fallback in nodes:
        return fallback
    return None


def compute_zone_update(
    node_id: str,
    graph_json: dict[str, Any],
    zone_history: list[dict[str, Any]] | None,
    *,
    is_first_visit: bool = False,
    reveal_exits: bool = False,
    defeat_flag: int | None = None,
) -> dict[str, Any] | None:
    """Compute a zone_update message payload for a given node.

    An exit names its destination once the destination is in
    ``zone_history``, or always with ``reveal_exits`` (a run on a seed known
    beforehand), which treats every exit as discovered. ``defeat_flag`` is the
    node's boss defeat flag as the mod reads it (``extract_boss_flags``), None
    when the node is no boss arena the mod tracks.

    Returns a dict matching ZoneUpdateMessage shape, or None if node not found.
    """
    nodes: dict[str, Any] = graph_json.get("nodes", {})
    node_data = nodes.get(node_id)
    if not isinstance(node_data, dict):
        return None

    display_name = node_data.get("display_name", node_id)
    tier = node_data.get("tier")
    if isinstance(tier, int | float):
        tier = int(tier)
    else:
        tier = None

    original_tier = node_data.get("original_tier")
    if isinstance(original_tier, int | float):
        original_tier = int(original_tier)
    else:
        original_tier = None

    # Build set of discovered node_ids from zone_history
    discovered_ids: set[str] = set()
    if zone_history:
        for entry in zone_history:
            nid = entry.get("node_id")
            if isinstance(nid, str):
                discovered_ids.add(nid)

    # Build exits list
    zones = node_data.get("zones", [])
    primary_zone = zones[0] if zones else None

    exits: list[dict[str, Any]] = []
    for exit_data in node_data.get("exits", []):
        if not isinstance(exit_data, dict):
            continue
        to_id = exit_data.get("to")
        text = exit_data.get("text", "")
        from_zone = exit_data.get("from")
        # Pass sub-zone display name separately so i18n can translate it.
        # ``from_zone`` is consumed by translate_zone_update() which
        # translates it and assembles it into ``text`` as "[Zone Name]".
        # For composite names ("Region - Dungeon - Boss"), keep only the
        # last segment to save overlay space.
        from_zone_label: str | None = None
        if from_zone and primary_zone and from_zone != primary_zone:
            full_name = exit_data.get("from_text") or _format_zone_name(from_zone)
            from_zone_label = full_name.rsplit(" - ", 1)[-1]
        to_node = nodes.get(to_id, {}) if isinstance(to_id, str) else {}
        to_name = to_node.get("display_name", to_id) if isinstance(to_node, dict) else str(to_id)
        discovered = reveal_exits or (isinstance(to_id, str) and to_id in discovered_ids)
        ex: dict[str, Any] = {
            "text": text,
            "to_name": to_name if discovered else UNDISCOVERED_EXIT_NAME,
            "discovered": discovered,
        }
        if discovered and isinstance(to_node, dict):
            # Actual boss(es) behind this gate, one entry per arena phase.
            # Consumed by translate_zone_update(), which translates each
            # name and replaces ``to_name`` with the ", "-joined result.
            bosses = boss_names(to_node)
            if bosses:
                ex["to_bosses"] = bosses
        if from_zone_label:
            ex["from_zone"] = from_zone_label
        exits.append(ex)

    layer = node_data.get("layer")
    if isinstance(layer, int | float):
        layer = int(layer)
    else:
        layer = None

    unused_exits = node_data.get("unused_exits")
    if isinstance(unused_exits, bool) or not isinstance(unused_exits, int) or unused_exits < 0:
        unused_exits = None

    return {
        "type": "zone_update",
        "node_id": node_id,
        "display_name": display_name,
        "tier": tier,
        "original_tier": original_tier,
        "layer": layer,
        "exits": exits,
        "unused_exits": unused_exits,
        "defeat_flag": defeat_flag,
        "is_first_visit": is_first_visit,
    }


def get_tier_for_node(node_id: str, graph_json: dict[str, Any]) -> int | None:
    """Get tier for a node_id from graph_json nodes.

    Returns None if node not found or if tier key is missing.
    """
    nodes: dict[str, Any] = graph_json.get("nodes", {})
    node_data = nodes.get(node_id, {})
    if isinstance(node_data, dict):
        tier = node_data.get("tier")
        if isinstance(tier, int | float):
            return int(tier)
    return None
