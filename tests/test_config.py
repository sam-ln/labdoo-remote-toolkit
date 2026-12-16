from labdoo_rtk.client import config as client_config
from labdoo_rtk.server import clientconfig
from labdoo_rtk.server import config as server_config


def test_server_generates_token(tmp_path):
    path = str(tmp_path / "labdoo-server.ini")
    cfg = server_config.load(path)
    assert cfg.token_generated
    assert len(cfg.token) >= 24
    again = server_config.load(path)
    assert again.token == cfg.token
    assert not again.token_generated


def test_server_replaces_placeholder_token(tmp_path):
    path = tmp_path / "labdoo-server.ini"
    path.write_text("[server]\n# keep me\ntoken = change-me\nport = 5000\n")
    cfg = server_config.load(str(path))
    assert cfg.token_generated and cfg.token != "change-me"
    text = path.read_text()
    assert "# keep me" in text and f"token = {cfg.token}" in text
    assert cfg.port == 5000


def test_generated_client_config_roundtrip(tmp_path):
    psk = 'p%ss w0rd;#"x'
    text = clientconfig.render("10.0.0.2", 47810, "tok123", "Labdoo WLAN", psk)
    p = tmp_path / "labdoo-client.ini"
    p.write_text(text)
    cfg = client_config.load(str(p))
    assert cfg.wifi_ssid == "Labdoo WLAN"
    assert cfg.wifi_psk == psk
    assert cfg.token == "tok123"
    assert cfg.host == "10.0.0.2"
    # the stick does not set the stress test; the server sends it
    assert cfg.stress_seconds == 60


def test_validate_wifi():
    assert clientconfig.validate("", "") is not None
    assert clientconfig.validate("", "", lan_only=True) is None
    assert clientconfig.validate("net", "") is None
    # WPA3 passwords may be short or long; spaces at the ends are allowed
    assert clientconfig.validate("net", "short") is None
    assert clientconfig.validate("net", "x" * 100) is None
    assert clientconfig.validate(" net ", " padded pw ") is None
    assert clientconfig.validate("n" * 33, "") is not None
    assert clientconfig.validate("net", "pass\nword") is not None


def test_config_with_padded_wifi_values_and_lan_only(tmp_path):
    p = tmp_path / "labdoo-client.ini"
    p.write_text(clientconfig.render(["10.0.0.2", "192.168.1.5"], 47810, "tok", " Net ", " pass word "))
    cfg = client_config.load(str(p))
    assert (cfg.wifi_ssid, cfg.wifi_psk) == (" Net ", " pass word ")
    assert cfg.hosts == ["10.0.0.2", "192.168.1.5"] and cfg.host == "10.0.0.2"
    text = clientconfig.render("10.0.0.2", 47810, "tok")
    assert "\n[wifi]\n" not in text and "stress_seconds" not in text
    p.write_text(text)
    cfg = client_config.load(str(p))
    assert cfg.wifi_ssid == "" and cfg.hosts == ["10.0.0.2"]


def test_invalid_values_fall_back_to_defaults(tmp_path):
    from labdoo_rtk.client import config

    p = tmp_path / "c.ini"
    p.write_text(
        "[server]\nport = abc\ntoken = t\n[checks]\nbluetooth_scan_seconds = 3m\n[shred]\nexclude_usb = maybe\n"
    )
    c = config.load(str(p))
    assert c.token == "t" and c.port == int(config.DEFAULTS["server"]["port"])
    assert c.bluetooth_scan_seconds == int(config.DEFAULTS["checks"]["bluetooth_scan_seconds"])
    assert c.shred_exclude_usb is True


def test_broken_file_does_not_crash(tmp_path):
    from labdoo_rtk.client import config

    p = tmp_path / "c.ini"
    p.write_text("port = 1\n[server\n")
    assert config.load(str(p)).port == int(config.DEFAULTS["server"]["port"])


def test_start_tasks_setting(tmp_path):
    path = str(tmp_path / "server.ini")
    assert server_config.load(path).start_tasks is True  # on unless switched off
    server_config.set_value(path, "start_tasks", "no")
    assert server_config.load(path).start_tasks is False
