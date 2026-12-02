"""Tests for pool TOML inheritance (deep_merge + resolve_pool_config)."""

from __future__ import annotations

import io
import zipfile

import pytest
import generate_pool
from generate_pool import (
    POOLS_DIR,
    add_dll_to_config,
    deep_merge,
    process_seed,
    relay_warnings,
    resolve_pool_config,
    run_speedfog,
    validate_pool_config,
)


class TestDeepMerge:
    def test_scalar_override(self):
        base = {"a": 1, "b": 2}
        override = {"b": 3}
        assert deep_merge(base, override) == {"a": 1, "b": 3}

    def test_nested_table_merge(self):
        base = {"t": {"a": 1, "b": 2}}
        override = {"t": {"b": 3, "c": 4}}
        assert deep_merge(base, override) == {"t": {"a": 1, "b": 3, "c": 4}}

    def test_array_replacement(self):
        base = {"arr": [1, 2, 3]}
        override = {"arr": [4, 5]}
        assert deep_merge(base, override) == {"arr": [4, 5]}

    def test_new_key_in_override(self):
        base = {"a": 1}
        override = {"b": 2}
        assert deep_merge(base, override) == {"a": 1, "b": 2}

    def test_new_table_in_override(self):
        base = {"a": 1}
        override = {"t": {"x": 1}}
        assert deep_merge(base, override) == {"a": 1, "t": {"x": 1}}

    def test_override_table_with_scalar(self):
        base = {"t": {"a": 1}}
        override = {"t": "replaced"}
        assert deep_merge(base, override) == {"t": "replaced"}

    def test_override_scalar_with_table(self):
        base = {"t": "scalar"}
        override = {"t": {"a": 1}}
        assert deep_merge(base, override) == {"t": {"a": 1}}

    def test_does_not_mutate_base(self):
        base = {"t": {"a": 1}}
        override = {"t": {"b": 2}}
        deep_merge(base, override)
        assert base == {"t": {"a": 1}}


class TestResolvePoolConfig:
    def test_resolves_with_extends(self):
        """standard.toml extends _base, should resolve with all sections."""
        resolved = resolve_pool_config("standard")
        assert "extends" not in resolved
        assert "display" in resolved

    def test_cycle_detection(self, tmp_path):
        """Circular extends should raise ValueError."""
        (tmp_path / "a.toml").write_text('extends = "b"\n[display]\nx = 1\n')
        (tmp_path / "b.toml").write_text('extends = "a"\n[display]\ny = 2\n')
        with pytest.raises(ValueError, match="Circular extends"):
            resolve_pool_config("a", _pools_dir=tmp_path)

    def test_chain_depth_limit(self, tmp_path):
        """Chains deeper than 6 should raise ValueError."""
        for i, child in enumerate("abcdefg"):
            parent = "abcdefg"[i + 1] if i + 1 < 7 else None
            if parent:
                (tmp_path / f"{child}.toml").write_text(
                    f'extends = "{parent}"\n[x]\n{child} = 1\n'
                )
            else:
                (tmp_path / f"{child}.toml").write_text(f"[x]\n{child} = 1\n")
        with pytest.raises(ValueError, match="too deep"):
            resolve_pool_config("a", _pools_dir=tmp_path)

    def test_simple_chain(self, tmp_path):
        """Child extends parent, values merge correctly."""
        (tmp_path / "parent.toml").write_text(
            "[run]\nseed = 0\n[display]\nname = 'parent'\ncolor = 'red'\n"
        )
        (tmp_path / "child.toml").write_text(
            'extends = "parent"\n[display]\nname = "child"\n'
        )
        resolved = resolve_pool_config("child", _pools_dir=tmp_path)
        assert resolved["display"]["name"] == "child"
        assert resolved["display"]["color"] == "red"
        assert resolved["run"]["seed"] == 0
        assert "extends" not in resolved

    def test_missing_parent_raises(self, tmp_path):
        """Extending a nonexistent file should raise FileNotFoundError."""
        (tmp_path / "child.toml").write_text('extends = "nonexistent"\n[x]\na = 1\n')
        with pytest.raises(FileNotFoundError):
            resolve_pool_config("child", _pools_dir=tmp_path)

    def test_extends_list_later_parent_wins(self, tmp_path):
        """When extends is a list, later parents override earlier ones."""
        (tmp_path / "a.toml").write_text("[x]\nk = 'from_a'\nonly_a = 1\n")
        (tmp_path / "b.toml").write_text("[x]\nk = 'from_b'\nonly_b = 2\n")
        (tmp_path / "child.toml").write_text('extends = ["a", "b"]\n[display]\nn = 1\n')
        resolved = resolve_pool_config("child", _pools_dir=tmp_path)
        assert resolved["x"]["k"] == "from_b"
        assert resolved["x"]["only_a"] == 1
        assert resolved["x"]["only_b"] == 2

    def test_extends_list_own_values_win(self, tmp_path):
        """Pool's own values override all listed parents."""
        (tmp_path / "a.toml").write_text("[x]\nk = 'from_a'\n")
        (tmp_path / "b.toml").write_text("[x]\nk = 'from_b'\n")
        (tmp_path / "child.toml").write_text(
            'extends = ["a", "b"]\n[x]\nk = "from_child"\n'
        )
        resolved = resolve_pool_config("child", _pools_dir=tmp_path)
        assert resolved["x"]["k"] == "from_child"

    def test_extends_list_resolves_parent_chains(self, tmp_path):
        """Each parent in the list is resolved recursively."""
        (tmp_path / "grand.toml").write_text("[x]\ng = 1\n")
        (tmp_path / "a.toml").write_text('extends = "grand"\n[x]\na = 1\n')
        (tmp_path / "b.toml").write_text("[x]\nb = 1\n")
        (tmp_path / "child.toml").write_text('extends = ["a", "b"]\n[display]\nn = 1\n')
        resolved = resolve_pool_config("child", _pools_dir=tmp_path)
        assert resolved["x"] == {"g": 1, "a": 1, "b": 1}

    def test_extends_list_cycle_detection(self, tmp_path):
        """A cycle through a list branch must still raise."""
        (tmp_path / "a.toml").write_text('extends = ["b"]\n[x]\na = 1\n')
        (tmp_path / "b.toml").write_text('extends = ["a"]\n[x]\nb = 1\n')
        with pytest.raises(ValueError, match="Circular extends"):
            resolve_pool_config("a", _pools_dir=tmp_path)

    def test_extends_list_depth_limit(self, tmp_path):
        """Depth limit applies through a list branch too."""
        (tmp_path / "sibling.toml").write_text("[x]\ns = 1\n")
        for i, child in enumerate("abcdefg"):
            parent = "abcdefg"[i + 1] if i + 1 < 7 else None
            if parent:
                (tmp_path / f"{child}.toml").write_text(
                    f'extends = ["{parent}", "sibling"]\n[x]\n{child} = 1\n'
                )
            else:
                (tmp_path / f"{child}.toml").write_text(f"[x]\n{child} = 1\n")
        with pytest.raises(ValueError, match="too deep"):
            resolve_pool_config("a", _pools_dir=tmp_path)

    def test_all_pools_resolve(self):
        """Every non-underscore pool must resolve without error."""
        for toml_path in POOLS_DIR.glob("*.toml"):
            if toml_path.stem.startswith("_"):
                continue
            resolved = resolve_pool_config(toml_path.stem)
            assert "extends" not in resolved
            assert "display" in resolved


class TestValidation:
    def test_complete_config_passes(self):
        resolved = resolve_pool_config("standard")
        errors = validate_pool_config(resolved, "standard")
        assert errors == []

    def test_missing_section_reports_error(self):
        config = {"display": {"sort_order": 1}}
        errors = validate_pool_config(config, "test")
        assert len(errors) > 0
        assert any("structure" in e for e in errors)

    def test_wrong_section_type_reports_error(self):
        config = {
            s: {}
            for s in (
                "display",
                "run",
                "structure",
                "starting_items",
                "care_package",
                "item_randomizer",
                "enemy",
                "requirements",
                "budget",
            )
        }
        config["structure"] = "oops"
        errors = validate_pool_config(config, "test")
        assert len(errors) == 1
        assert "table" in errors[0]

    def test_all_pools_validate(self):
        """Every pool must pass validation after resolution."""
        for toml_path in POOLS_DIR.glob("*.toml"):
            if toml_path.stem.startswith("_"):
                continue
            resolved = resolve_pool_config(toml_path.stem)
            errors = validate_pool_config(resolved, toml_path.stem)
            assert errors == [], f"{toml_path.stem}: {errors}"


class TestModConfig:
    def test_add_dll_appends_to_populated_list(self, tmp_path):
        modengine_dir = tmp_path / "modengine2"
        modengine_dir.mkdir()
        config = modengine_dir / "config_speedfog.toml"
        config.write_text(
            "[modengine]\n"
            "debug = false\n"
            "external_dlls = [\n"
            '    "..\\\\lib\\\\RandomizerHelper.dll",\n'
            "]\n",
            encoding="utf-8",
        )

        assert add_dll_to_config(tmp_path) is True

        content = config.read_text(encoding="utf-8")
        assert '    "..\\\\lib\\\\speedfog_racing.dll",' in content
        assert '    "..\\\\lib\\\\RandomizerHelper.dll",' in content

    def test_add_dll_to_empty_list(self, tmp_path):
        modengine_dir = tmp_path / "modengine2"
        modengine_dir.mkdir()
        config = modengine_dir / "config_speedfog.toml"
        config.write_text(
            "[modengine]\ndebug = false\nexternal_dlls = []\n",
            encoding="utf-8",
        )

        assert add_dll_to_config(tmp_path) is True

        assert '    "..\\\\lib\\\\speedfog_racing.dll",' in config.read_text(
            encoding="utf-8"
        )

    def test_add_dll_is_idempotent(self, tmp_path):
        modengine_dir = tmp_path / "modengine2"
        modengine_dir.mkdir()
        config = modengine_dir / "config_speedfog.toml"
        config.write_text(
            "[modengine]\n"
            "external_dlls = [\n"
            '    "..\\\\lib\\\\speedfog_racing.dll",\n'
            "]\n",
            encoding="utf-8",
        )

        assert add_dll_to_config(tmp_path) is True
        assert (
            config.read_text(encoding="utf-8").count(
                '"..\\\\lib\\\\speedfog_racing.dll"'
            )
            == 1
        )

    def test_add_dll_missing_config_fails(self, tmp_path):
        assert add_dll_to_config(tmp_path) is False

    def test_process_seed_does_not_bundle_the_dll(self, tmp_path):
        """The server appends the current DLL at download: zips only register it."""
        seed_dir = tmp_path / "seed"
        (seed_dir / "modengine2").mkdir(parents=True)
        (seed_dir / "modengine2" / "config_speedfog.toml").write_text(
            "[modengine]\nexternal_dlls = []\n", encoding="utf-8"
        )
        (seed_dir / "lib").mkdir()
        (seed_dir / "lib" / "RandomizerHelper.dll").write_bytes(b"helper")
        out_dir = tmp_path / "out"
        out_dir.mkdir()

        assert process_seed(seed_dir, out_dir, "abc123def456") is True

        with zipfile.ZipFile(out_dir / "seed_abc123def456.zip") as zf:
            names = zf.namelist()
            assert not [n for n in names if n.endswith("speedfog_racing.dll")]
            config = zf.read(
                "speedfog_abc123def456/modengine2/config_speedfog.toml"
            ).decode("utf-8")
            assert '"..\\\\lib\\\\speedfog_racing.dll"' in config

    def test_process_seed_without_lib_dir(self, tmp_path):
        """lib/ is no longer created by a DLL copy: the helper config creates it."""
        seed_dir = tmp_path / "seed"
        (seed_dir / "modengine2").mkdir(parents=True)
        (seed_dir / "modengine2" / "config_speedfog.toml").write_text(
            "[modengine]\nexternal_dlls = []\n", encoding="utf-8"
        )
        out_dir = tmp_path / "out"
        out_dir.mkdir()

        assert process_seed(seed_dir, out_dir, "abc123def456") is True

        with zipfile.ZipFile(out_dir / "seed_abc123def456.zip") as zf:
            assert (
                "speedfog_abc123def456/lib/RandomizerHelper_config.ini" in zf.namelist()
            )


class TestRunSpeedfogCommand:
    @pytest.fixture
    def commands(self, monkeypatch):
        """Replace the speedfog subprocess; yield the commands it was given."""
        seen: list[list[str]] = []

        class FakeProc:
            returncode = 0
            stdout = io.StringIO("")

            def __init__(self, command, **kwargs):
                seen.append(command)

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def kill(self):
                pass

        monkeypatch.setattr(generate_pool.subprocess, "Popen", FakeProc)
        return seen

    def test_max_attempts_is_forwarded(self, commands, tmp_path):
        (tmp_path / "123").mkdir()

        seed_dir = run_speedfog(
            tmp_path, tmp_path / "c.toml", tmp_path, tmp_path, max_attempts=3000
        )

        assert seed_dir == tmp_path / "123"
        command = commands[0]
        assert command[command.index("--max-attempts") + 1] == "3000"

    def test_cli_default_raises_speedfog_attempts(self, monkeypatch):
        monkeypatch.setattr("sys.argv", ["generate_pool.py", "--pool", "standard"])

        assert generate_pool.parse_args().max_attempts == 300

    def test_speedfog_default_attempts_without_the_option(self, commands, tmp_path):
        run_speedfog(tmp_path, tmp_path / "c.toml", tmp_path, tmp_path)

        assert "--max-attempts" not in commands[0]


class TestRelayWarnings:
    """What a successful build's log says about its relay block, which the
    log's deletion would otherwise hide."""

    @staticmethod
    def _logged(lines: list[str]) -> list[str]:
        """The lines as the log holds them: speedfog stamps what its tools
        print with the elapsed time (``format_elapsed_prefix``)."""
        return [f"[+{37.5 + i:6.1f}s] {line}\n" for i, line in enumerate(lines)]

    def test_a_clean_build_has_none(self):
        log = self._logged(
            [
                "Loading game data...",
                "relay: Chapel and Roundtable fast travel gated by flag 1050290502",
                "relay: flag 1050290510 -> stormveil_1a2b (warp to region 10002800)",
                "relay: 29 connection warp event(s)",
                "relay: 36 graph warp(s) locked behind flag 1050290500",
                "relay: music for 23 bosses, 12 themes",
                # Information, not a defect: the game never awards that row.
                "relay: boss 10000800: ItemLotParam_map[10000] left out, its flag 60110 is"
                " raised at game start with a starting item, so the game never awards it",
                "relay: loot of 50 boss(es) written to /tmp/x/relay_loot.json,"
                " 49 rune SpEffect row(s)",
                "Done.",
            ]
        )
        assert relay_warnings(log) == []

    def test_what_a_boss_cannot_share_is_kept_without_its_time_stamp(self):
        incomplete = [
            "relay: boss 10000800 is not in the boss loot table: its runes only",
            "relay: boss 11000800: no GameAreaParam row 11000800, no runes",
            "relay: boss 12000800: ItemLotParam_map[20100] slot 2: item 5 of category 9"
            " cannot be given, skipped",
            "relay: pickup flag 510600 is in the loot of both boss 1 and boss 2: it"
            " cannot tell which of them the game paid",
            "Warning: relay: no warp found for region(s) 10002800, connection"
            " 1050294007 left out",
        ]
        log = self._logged(["relay: 29 connection warp event(s)", *incomplete, "Done."])
        assert relay_warnings(log) == incomplete

    def test_the_music_warnings_are_kept(self):
        warnings = [
            "Warning: relay: no boss music found for 99999800",
            "Warning: relay: boss music of 1044360800 differs between two maps",
        ]
        log = self._logged(["relay: music for 23 bosses, 12 themes", *warnings])
        assert relay_warnings(log) == warnings

    def test_a_relay_line_it_does_not_know_is_kept(self):
        # A line added to the generator since: shown rather than assumed harmless.
        assert relay_warnings(self._logged(["relay: something new happened"])) == [
            "relay: something new happened"
        ]

    def test_a_line_speedfog_prints_itself_carries_no_time_stamp(self):
        assert relay_warnings(
            ["relay: boss 1: no GameAreaParam row 1, no runes\n"]
        ) == ["relay: boss 1: no GameAreaParam row 1, no runes"]
