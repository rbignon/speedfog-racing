"""The seed's boss music table (graph.json 4.20, ``relay.music``)."""

import pytest

from speedfog_racing.services.relay import relay_music, relay_music_problem, seed_has_relay
from tests.relay_fixtures import (
    BOSS_FLAG,
    FINAL_BOSS_FLAG,
    HEAT_FLAGS,
    MUSIC_FLAG,
    RELAY_BLOCK,
)

_HEAT = [1050292900, 1050292901]


def _music(boss: dict) -> dict:
    return {"heat_flags": _HEAT, "bosses": {"10000800": boss}}


def test_the_music_table_reads_the_bosses_by_defeat_flag():
    music = relay_music({"relay": RELAY_BLOCK})
    assert music is not None
    assert music.bosses[BOSS_FLAG].flag == MUSIC_FLAG
    assert music.bosses[FINAL_BOSS_FLAG].heat_up_flags == [19002802, 19002803]
    assert music.heat_flags == HEAT_FLAGS


def test_a_relay_block_without_music_is_still_a_relay_seed():
    block = {k: v for k, v in RELAY_BLOCK.items() if k != "music"}
    assert seed_has_relay({"relay": block}) is True
    assert relay_music({"relay": block}) is None
    assert relay_music_problem({"relay": block}) is None
    assert relay_music({}) is None
    assert relay_music_problem({}) is None


def test_a_boss_without_heat_up_flags_is_valid():
    graph = {"relay": {**RELAY_BLOCK, "music": _music({"flag": 1050292000, "heat_up_flags": []})}}
    music = relay_music(graph)
    assert music is not None
    assert music.bosses[BOSS_FLAG].heat_up_flags == []
    assert relay_music_problem(graph) is None


@pytest.mark.parametrize(
    "music",
    [
        "x",
        {"heat_flags": [1050292900], "bosses": {}},
        {"heat_flags": [1050292900, 1050297901], "bosses": {}},  # a heat flag of another category
        {"heat_flags": [1050292900, True], "bosses": {}},
        _music({"flag": 1050297000, "heat_up_flags": []}),
        _music({"flag": 1050292000, "heat_up_flags": [1, 2, 3]}),
        _music({"flag": 1050292000, "heat_up_flags": [0]}),
        _music({"flag": 1050292000, "heat_up_flags": [2**32]}),
        _music({"flag": 1050292000, "heat_up_flags": [True]}),
        _music({"flag": True, "heat_up_flags": []}),
        {"heat_flags": _HEAT, "bosses": {"boss": {"flag": 1050292000, "heat_up_flags": []}}},
        {"heat_flags": _HEAT, "bosses": {"0": {"flag": 1050292000, "heat_up_flags": []}}},
        {"heat_flags": _HEAT, "bosses": {"-5": {"flag": 1050292000, "heat_up_flags": []}}},
        {"heat_flags": _HEAT, "bosses": {" 5": {"flag": 1050292000, "heat_up_flags": []}}},
    ],
)
def test_a_malformed_music_table_is_read_as_absent_and_named(music):
    graph = {"relay": {**RELAY_BLOCK, "music": music}}
    assert relay_music(graph) is None
    assert relay_music_problem(graph)
    assert seed_has_relay(graph) is True
