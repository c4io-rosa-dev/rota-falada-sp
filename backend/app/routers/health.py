from fastapi import APIRouter, Depends, Request
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.db import get_db
from app.schemas.health import HealthOut
from app.services.ors_client import OrsFixtureClient

VERSAO = "0.1.0"

router = APIRouter(tags=["saude"])


@router.get("/health", response_model=HealthOut)
def health(request: Request, db: Session = Depends(get_db)) -> HealthOut:  # noqa: B008
    ultimo_etl = None
    try:
        db.execute(text("SELECT 1"))
        ultimo_etl = db.execute(
            text("SELECT max(fim) FROM etl_execucao WHERE status = 'ok'")
        ).scalar_one_or_none()
        banco = "ok"
    except Exception:
        banco = "indisponivel"

    # mesmo cliente ORS usado por POST /api/rotas (app.state.cliente_ors,
    # ver main.create_app e routers/rotas.py): o EstadoCota que ele carrega
    # já reflete os headers x-ratelimit-* da última chamada real ao ORS.
    cliente_ors = request.app.state.cliente_ors
    estado_ors = cliente_ors.estado
    modo_fixtures = isinstance(cliente_ors, OrsFixtureClient)
    ors = "fixtures" if modo_fixtures else estado_ors.situacao

    # sempre HTTP 200: o Render reinicia o serviço se o health check falhar, e
    # reiniciar não conserta o ORS (as rotas seguem no roteamento de reserva).
    return HealthOut(
        status="ok" if banco == "ok" and ors != "falhando" else "degradado",
        versao=VERSAO,
        banco=banco,
        ultimo_etl=ultimo_etl,
        ors=ors,
        ors_erro=estado_ors.erro,
        ors_erro_http=estado_ors.erro_http,
        ors_erro_em=estado_ors.erro_em,
        ors_cota_restante=estado_ors.restante,
        ors_cota_reset=estado_ors.reset_em,
        modo_fixtures=modo_fixtures,
    )
