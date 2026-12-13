from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="GS_", env_file=".env", extra="ignore")

    # where metadata comes from
    meta_api_base: str = "https://api.linked-systems.uk/api/meta/v2/"
    metadata_viewer_url: str = "https://platforms.bodc.ac.uk/metadata-viewer/?DeploymentId={id}"
    fixture_dir: str | None = None  # read a saved snapshot instead of the live API
    nvs_sparql_url: str = "https://vocab.nerc.ac.uk/sparql/sparql"

    # storage
    database_url: str = "postgresql://postgres@localhost:5432/glidersearch"

    # HTTP behaviour
    cache_max_age: int = 300
    rate_limit_per_minute: int = 120
    search_rate_limit_per_minute: int = 20
    page_size_default: int = 20
    page_size_max: int = 100


@lru_cache
def get_settings() -> Settings:
    return Settings()
