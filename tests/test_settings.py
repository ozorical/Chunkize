from endstone_chunkize.settings import Settings, write_mode


def write_config(folder, text):
    (folder / "config.toml").write_text(text, encoding="utf-8")


def test_first_run_writes_a_default_config(tmp_path):
    settings = Settings(str(tmp_path))
    assert (tmp_path / "config.toml").is_file()
    assert settings.mode == "medium"
    assert settings.max_active_areas == 6
    assert settings.pause_while_players_online is False
    assert settings.resume_delay_seconds == 30


def test_mode_preset_applies_and_keys_override_it(tmp_path):
    write_config(tmp_path, '[generation]\nmode = "intense"\nsettleSeconds = 4\n')
    settings = Settings(str(tmp_path))
    assert settings.max_active_areas == 10
    assert settings.settle_seconds == 4


def test_unknown_mode_falls_back_to_medium(tmp_path):
    write_config(tmp_path, '[generation]\nmode = "ludicrous"\n')
    assert Settings(str(tmp_path)).mode == "medium"


def test_broken_config_falls_back_to_defaults(tmp_path):
    write_config(tmp_path, "[generation\nmode = ")
    assert Settings(str(tmp_path)).mode == "medium"


def test_batches_always_fit_a_ticking_area(tmp_path):
    write_config(tmp_path, "[generation]\nedgeMargin = 2\ncellChunks = 10\nmaxActiveAreas = 40\nminActiveAreas = 99\n")
    settings = Settings(str(tmp_path))
    assert settings.cell_chunks + 2 * settings.edge_margin <= 10
    assert settings.max_active_areas == 10
    assert settings.min_active_areas == 10


def test_write_mode_replaces_the_current_mode(tmp_path):
    Settings(str(tmp_path))
    write_mode(str(tmp_path), "light")
    text = (tmp_path / "config.toml").read_text(encoding="utf-8")
    assert text.count("mode =") == 1
    assert Settings(str(tmp_path)).mode == "light"


def test_write_mode_adds_a_generation_section_when_missing(tmp_path):
    write_config(tmp_path, "[progress]\nautoResume = false\n")
    write_mode(str(tmp_path), "intense")
    settings = Settings(str(tmp_path))
    assert settings.mode == "intense"
    assert settings.auto_resume is False
