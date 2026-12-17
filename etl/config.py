"""Runtime configuration loaded from environment variables and the `.env` file."""

from functools import lru_cache

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Warehouse layers created by docker/postgres-init/01-init.sh.
WAREHOUSE_SCHEMAS: tuple[str, ...] = ("raw", "staging", "validation", "marts")


class Settings(BaseSettings):
    """Connection and pipeline settings. Field names map to upper-case env vars."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # PostGIS
    pg_host: str = "localhost"
    pg_port: int = Field(default=5432, ge=1, le=65535)
    pg_user: str = "hdised"
    pg_password: SecretStr = SecretStr("hdised_dev_pass")
    pg_db: str = "hdised"

    # Neo4j
    neo4j_uri: str = "bolt://localhost:7687"
    neo4j_user: str = "neo4j"
    neo4j_password: SecretStr = SecretStr("hdised_dev_pass")

    # Ollama (local LLM)
    ollama_url: str = "http://localhost:11434"
    ollama_model: str = "qwen2.5-coder:7b"

    # Georeferencing and validation
    target_srid: int = 2180
    # EPSG:2180 point where the centre of the network is placed (default: Poznan centre).
    georef_origin_x: float = 358900.0
    georef_origin_y: float = 506500.0
    georef_rotation_deg: float = 0.0
    # Metres per local EPANET unit; empty = fitted from pipe lengths.
    georef_scale: float | None = Field(default=None, gt=0)

    @field_validator("georef_scale", mode="before")
    @classmethod
    def _empty_scale_is_none(cls, value: object) -> object:
        """`GEOREF_SCALE=` (empty) means: fit the scale from pipe lengths."""
        if isinstance(value, str) and not value.strip():
            return None
        return value

    snap_tolerance_m: float = Field(default=0.5, gt=0)

    @property
    def pg_conninfo(self) -> str:
        """libpq connection string for psycopg."""
        return (
            f"host={self.pg_host} port={self.pg_port} dbname={self.pg_db} "
            f"user={self.pg_user} password={self.pg_password.get_secret_value()}"
        )


@lru_cache
def get_settings() -> Settings:
    """Return a cached Settings instance."""
    return Settings()
