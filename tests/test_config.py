from juice import config


def test_setting_precedence(tmp_path, monkeypatch):
    monkeypatch.setenv("JUICE_HOME", str(tmp_path))
    monkeypatch.delenv("JUICE_OPENAI_COMPAT_BASE_URL", raising=False)
    assert config.openai_compat_base_url() == config.DEFAULT_LOCAL_URL
    config.save_config({"openai_compat_base_url": "http://ms-s1:8080/v1/"})
    assert config.openai_compat_base_url() == "http://ms-s1:8080/v1"
    assert config.setting_source("openai_compat_base_url") == "config"
    monkeypatch.setenv("JUICE_OPENAI_COMPAT_BASE_URL", "http://env:1/v1")
    assert config.openai_compat_base_url() == "http://env:1/v1"
    config.save_config({"openai_compat_base_url": ""})
    assert "openai_compat_base_url" not in config.load_config()
