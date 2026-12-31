import json

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


def parsear_origens(valor: str) -> list[str]:
    """Aceita JSON (["a","b"]) ou lista separada por vírgulas (a, b), ignorando vazios."""
    texto = valor.strip()
    if not texto:
        return []
    if texto.startswith("["):
        return [str(item).strip() for item in json.loads(texto) if str(item).strip()]
    return [parte.strip() for parte in texto.split(",") if parte.strip()]


def normalizar_url_banco(valor: str) -> str:
    """Força o driver psycopg 3: painéis como Supabase e Render entregam 'postgresql://'
    ou 'postgres://', que fariam o SQLAlchemy procurar o psycopg2 (não instalado)."""
    texto = valor.strip()
    for prefixo in ("postgresql://", "postgres://"):
        if texto.startswith(prefixo):
            return "postgresql+psycopg://" + texto[len(prefixo) :]
    return texto


class Settings(BaseSettings):
    """Configuração lida de variáveis de ambiente e do .env da raiz do repositório."""

    model_config = SettingsConfigDict(env_file=("../.env", ".env"), extra="ignore")

    app_env: str = "dev"
    database_url: str = "postgresql+psycopg://postgres:dev@localhost:5433/acessibilidade"
    # string crua para não exigir JSON no painel do Render; ver cors_origins_lista
    cors_origins: str = "http://localhost:5173"
    use_fixtures: bool = False
    sptrans_token: str | None = None
    ors_api_key: str | None = None
    ors_base_url: str = "https://api.heigit.org/openrouteservice"
    ors_timeout_s: float = 15.0

    # URL do projeto Supabase (pública); habilita o login. Sem ela, rotas com login dão 503.
    supabase_url: str | None = None
    # chave de serviço do Supabase, só para o Storage das fotos (segredo; só no Render)
    supabase_service_role_key: str | None = None

    @field_validator("database_url")
    @classmethod
    def _driver_psycopg(cls, valor: str) -> str:
        return normalizar_url_banco(valor)

    @property
    def cors_origins_lista(self) -> list[str]:
        return parsear_origens(self.cors_origins)


settings = Settings()
