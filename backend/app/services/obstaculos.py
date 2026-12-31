"""Obstáculos perto de um caminho já calculado, para a lista e o mapa da rota.

A classificação é a do roteamento (`barreira_geom.barreiras_no_corredor`), para a tela
nunca dizer de um obstáculo algo diferente do que a rota fez com ele. Nada é gravado.
"""

from __future__ import annotations

from shapely.geometry import LineString, Point
from sqlalchemy.orm import Session

from app.schemas.barreira import ObstaculoOut
from app.services.barreira_geom import PROJ_4326_31983, barreiras_no_corredor, corredor

# o dobro do corredor da rota (50 m): o obstáculo que causou um desvio fica fora do caminho final
RAIO_CAMINHO_M = 100.0


def no_caminho(db: Session, coordenadas: list[tuple[float, float]]) -> list[ObstaculoOut]:
    """Na ordem em que aparecem no caminho, da partida à chegada."""
    linha = LineString(coordenadas)
    linha_m = LineString([PROJ_4326_31983.transform(*c) for c in coordenadas])
    candidatas = barreiras_no_corredor(db, corredor(linha, RAIO_CAMINHO_M), incluir_sem_efeito=True)

    itens: list[tuple[float, str, ObstaculoOut]] = []
    for b in candidatas:
        ponto_m = Point(*PROJ_4326_31983.transform(b.geom.x, b.geom.y))
        obstaculo = ObstaculoOut(
            id=b.id,
            origem=b.origem,
            categoria=b.categoria,
            efeito=b.severidade,
            lat=b.geom.y,
            lon=b.geom.x,
            distancia_m=round(ponto_m.distance(linha_m), 1),
            confirmacoes=b.confirmacoes,
            data_referencia=b.data_referencia,
        )
        itens.append((linha_m.project(ponto_m), f"{b.origem}{b.id:012d}", obstaculo))
    return [obstaculo for *_, obstaculo in sorted(itens, key=lambda item: item[:2])]
