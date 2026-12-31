"""`POST /api/barreiras/caminho`: obstáculos perto do caminho, com o critério do roteamento."""

from datetime import date, timedelta

import pytest
from sqlalchemy import text

from app.main import create_app
from app.services.barreira_geom import PROJ_31983_4326

ROTA = "/api/barreiras/caminho"
_X0, _Y0 = 400_000.0, 7_340_000.0  # bem fora das area_piloto reais


def _ponto(leste_m: float, norte_m: float = 0.0) -> tuple[float, float]:
    return PROJ_31983_4326.transform(_X0 + leste_m, _Y0 + norte_m)


CAMINHO = {"coordenadas": [_ponto(0), _ponto(300)]}


def _colaborativa(db, leste, norte, severidade, status, categoria="escada", dias=0) -> int:
    lon, lat = _ponto(leste, norte)
    return db.execute(
        text(
            "INSERT INTO barreira_colaborativa "
            "(categoria, severidade, status, confirmacoes, geom, fonte_id, criado_em) VALUES "
            "(:categoria, :severidade, :status, 2, ST_SetSRID(ST_MakePoint(:lon, :lat), 4326), "
            " (SELECT id FROM fonte_dados WHERE chave = 'colaborativo'), "
            " now() - make_interval(days => :dias)) RETURNING id"
        ),
        {
            "categoria": categoria,
            "severidade": severidade,
            "status": status,
            "lon": lon,
            "lat": lat,
            "dias": dias,
        },
    ).scalar_one()


def _oficial(db, leste, categoria, aberta_ha_dias, finalizada=False) -> None:
    lon, lat = _ponto(leste)
    hoje = date.today()  # noqa: DTZ011 — a coluna é DATE, sem fuso
    db.execute(
        text(
            "INSERT INTO barreira_oficial (id, categoria, servico, status, data_abertura, "
            " data_finalizacao, geom, fonte_id, data_referencia) VALUES "
            "((SELECT coalesce(max(id), 0) + 1 FROM barreira_oficial), :categoria, 's', 'aberta', "
            " :abertura, :fim, ST_SetSRID(ST_MakePoint(:lon, :lat), 4326), "
            " (SELECT id FROM fonte_dados WHERE chave = 'sp156'), :hoje)"
        ),
        {
            "categoria": categoria,
            "abertura": hoje - timedelta(days=aberta_ha_dias),
            "fim": hoje if finalizada else None,
            "lon": lon,
            "lat": lat,
            "hoje": hoje,
        },
    )


@pytest.mark.integration
def test_ordem_do_caminho_efeito_e_distancia(cliente_api, db_transacional):
    _colaborativa(db_transacional, 250, 0, "dificulta", "validada", "piso_irregular")
    # fora do corredor de 50 m da rota, mas dentro dos 100 m da tela: é o que causa desvio
    _colaborativa(db_transacional, 50, 80, "intransponivel", "validada")
    _colaborativa(db_transacional, 150, 10, "intransponivel", "pendente")
    _colaborativa(db_transacional, 200, 0, "informativo", "validada", "sem_piso_tatil")

    resposta = cliente_api.post(ROTA, json=CAMINHO)

    assert resposta.status_code == 200
    itens = resposta.json()
    assert [i["efeito"] for i in itens] == [
        "intransponivel",
        "pendente",
        "informativo",
        "dificulta",
    ]
    assert itens[0]["distancia_m"] == pytest.approx(80, abs=1)
    lon, lat = _ponto(50, 80)
    assert (itens[0]["lon"], itens[0]["lat"]) == pytest.approx((lon, lat), abs=1e-6)
    assert "autor" not in resposta.text


@pytest.mark.integration
def test_encerradas_e_distantes_ficam_de_fora(cliente_api, db_transacional):
    for status in ("contestada", "resolvida", "expirada", "removida"):
        _colaborativa(db_transacional, 100, 0, "intransponivel", status)
    _colaborativa(db_transacional, 100, 130, "intransponivel", "validada")
    _oficial(db_transacional, 100, "calcada_danificada", 10, finalizada=True)

    assert cliente_api.post(ROTA, json=CAMINHO).json() == []


@pytest.mark.integration
def test_oficiais_seguem_a_regra_do_roteamento(cliente_api, db_transacional):
    _oficial(db_transacional, 50, "obstaculo_calcada", 10)
    _oficial(db_transacional, 100, "obstaculo_calcada", 200)  # vencida: a rota ignora
    _oficial(db_transacional, 150, "calcada_danificada", 400)

    itens = cliente_api.post(ROTA, json=CAMINHO).json()

    assert [(i["origem"], i["categoria"], i["efeito"]) for i in itens] == [
        ("oficial", "obstaculo_calcada", "intransponivel"),
        ("oficial", "calcada_danificada", "dificulta"),
    ]


@pytest.mark.parametrize(
    "coordenadas",
    [[], [[-46.6, -23.6]], [[-23.6, -46.6], [-23.7, -46.7]], [[0, 0], [1, 1]], "x"],
)
def test_caminho_invalido_da_422(coordenadas):
    from fastapi.testclient import TestClient

    resposta = TestClient(create_app()).post(ROTA, json={"coordenadas": coordenadas})
    assert resposta.status_code == 422
