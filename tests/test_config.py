import pytest
from pydantic import ValidationError

from etl.config import WAREHOUSE_SCHEMAS, Settings


def test_defaults_match_env_example(settings):
    assert settings.pg_host == "localhost"
    assert settings.pg_port == 5432
    assert settings.pg_db == "hdised"
    assert settings.neo4j_uri == "bolt://localhost:7687"
    assert settings.target_srid == 2180
    assert settings.snap_tolerance_m == 0.5


def test_environment_overrides_defaults(monkeypatch):
    monkeypatch.setenv("PG_PORT", "15432")
    monkeypatch.setenv("TARGET_SRID", "4326")
    s = Settings(_env_file=None)
    assert s.pg_port == 15432
    assert s.target_srid == 4326


def test_reads_dotenv_file(tmp_path):
    env = tmp_path / ".env"
    env.write_text("PG_DB=other_db\nNEO4J_USER=admin\nNEO4J_HEAP=512M\n")
    s = Settings(_env_file=env)
    assert s.pg_db == "other_db"
    assert s.neo4j_user == "admin"  # unknown keys such as NEO4J_HEAP are ignored


def test_passwords_are_not_leaked_in_repr(monkeypatch):
    monkeypatch.setenv("PG_PASSWORD", "s3cret")
    s = Settings(_env_file=None)
    assert "s3cret" not in repr(s)
    assert "password=s3cret" in s.pg_conninfo


def test_invalid_port_is_rejected(monkeypatch):
    monkeypatch.setenv("PG_PORT", "70000")
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_warehouse_schemas_match_init_script():
    from pathlib import Path

    script = Path(__file__).parents[1] / "docker/postgres-init/01-init.sh"
    text = script.read_text()
    for schema in WAREHOUSE_SCHEMAS:
        assert f"CREATE SCHEMA IF NOT EXISTS {schema};" in text


@pytest.mark.parametrize("raw", ["", "  "])
def test_empty_georef_scale_means_fitted(monkeypatch, raw):
    monkeypatch.setenv("GEOREF_SCALE", raw)
    assert Settings(_env_file=None).georef_scale is None


def test_georef_scale_override(monkeypatch):
    monkeypatch.setenv("GEOREF_SCALE", "150.5")
    assert Settings(_env_file=None).georef_scale == 150.5
