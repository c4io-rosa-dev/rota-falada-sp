"""Orquestração da rota acessível: duas passadas no ORS por nível de
exigência, fallback progressivo (3 → 6 → 10 → `any`), fallback determinístico
em pgRouting quando o ORS não devolve rota em nenhum nível (ou estoura cota),
enriquecimento dos passos e cache.

Fiel ao algoritmo do spec (seção 6) e do plano (Tarefa 6):
1. calcula a chave de cache a partir do corredor *provisório* (buffer de
   50 m da reta origem→destino — ainda não sabemos a geometria real da
   rota); cache válido → devolve direto, `cache=True`.
2. para cada nível de `maximum_incline`, a partir do pedido: 1ª passada sem
   `avoid_polygons`; se o corredor real da resposta cruza alguma barreira
   `intransponivel`, 2ª passada com `avoid_polygons`. `sem_rota` em
   qualquer passada tenta o próximo nível; cota/indisponibilidade abandona
   o ORS de vez e cai para pgRouting.
3. sem rota do ORS em nenhum nível → `rota_pgrouting`; sem rota também ali
   → `RotaNaoEncontrada`.
4. os passos brutos (do motor que deu certo) viram `Passo` via
   `enriquecer_passos`; a duração de cada passo (e o total) é recalculada
   com a `velocidade_kmh` do perfil pedido — nem o ORS nem o pgRouting
   sabem essa velocidade.
5. grava no cache antes de devolver.
"""

from __future__ import annotations

import math
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from shapely.geometry import LineString, mapping

from app.schemas.rota import Aviso, Passo, RotaOut
from app.services import cache_rota
from app.services.barreira_geom import (
    PROJ_4326_31983,
    PROJ_31983_4326,
    barreiras_no_corredor,
    corredor,
    hash_barreiras,
    poligonos_para_evitar,
)
from app.services.enriquecimento import enriquecer_passos
from app.services.ors_client import OrsErro, OrsFixtureClient
from app.services.pgrouting import PassoBruto, instrucoes, rota_pgrouting

if TYPE_CHECKING:
    from datetime import datetime

    from sqlalchemy.orm import Session

    from app.schemas.rota import PerfilAcessibilidade, RotaIn
    from app.services.barreira_geom import BarreiraCandidata
    from app.services.ors_client import OrsClient

# ordem do fallback progressivo de `maximum_incline` (Global Constraints do
# Plano 4): sempre começa no valor pedido e avança até 'any'.
NIVEIS_ORDENADOS: tuple[int | str, ...] = (3, 6, 10, "any")

_MENSAGEM_ROTA_NAO_ENCONTRADA = "Não encontramos rota acessível entre esses pontos na área piloto."

_MENSAGEM_MOTOR_FALLBACK = (
    "O serviço de rotas principal não respondeu com uma rota; usamos o roteamento de "
    "reserva, que não mede a inclinação. Confira cada passo."
)

# deslocamento testado quando o ponto pedido cai numa calçada isolada da malha do ORS
_DESLOCAMENTO_M = 25.0

# tipos de instrução do ORS (GraphHopper/ORS `step.type`) que viram virada à
# esquerda/direita; os demais (reto, entra/sai de rotatória, chegada,
# partida, meia-volta) viram 'siga' — mesma granularidade determinística do
# fallback pgRouting (Tarefa 4), sem nenhuma heurística de IA.
_TIPOS_ESQUERDA = frozenset({0, 2, 4, 12})
_TIPOS_DIREITA = frozenset({1, 3, 5, 13})


class RotaNaoEncontrada(Exception):
    """Nenhum motor (ORS em nenhum nível, nem pgRouting) encontrou rota
    acessível entre os pontos pedidos.

    `erro_ors`, quando presente, é o `OrsErro` que tirou o ORS do laço de
    níveis antes de esgotá-los (cota diária/por minuto ou indisponibilidade)
    — o router (Tarefa 7) usa isso para decidir entre 404 (nenhum motor acha
    rota mesmo) e 503 (o ORS caiu e o pgRouting, subsidiário, também não
    achou nada nessa dupla de pontos)."""

    def __init__(
        self, mensagem: str = _MENSAGEM_ROTA_NAO_ENCONTRADA, *, erro_ors: OrsErro | None = None
    ):
        self.erro_ors = erro_ors
        super().__init__(mensagem)


class _OrsIndisponivel(Exception):
    """Sinal interno: a chamada ao ORS falhou por cota ou indisponibilidade
    (não por falta de rota) — sai do laço de níveis e vai para pgRouting."""

    def __init__(self, erro: OrsErro):
        self.erro = erro
        super().__init__(str(erro))


@dataclass
class _ResultadoOrs:
    """Uma resposta do ORS já aceita (1ª ou 2ª passada) para um nível de
    exigência, com o corredor e as barreiras `dificulta` já resolvidos —
    para não recalculá-los de novo depois de escolher o nível vencedor."""

    resposta: dict[str, Any]
    linha: LineString
    corredor: Any  # Polygon (EPSG:4326)
    barreiras_dificulta: list[BarreiraCandidata]


def _niveis_a_partir(pedido: int | str) -> tuple[int | str, ...]:
    indice = NIVEIS_ORDENADOS.index(pedido)
    return NIVEIS_ORDENADOS[indice:]


def _coords(entrada: RotaIn) -> list[tuple[float, float]]:
    return [(entrada.origem.lng, entrada.origem.lat), (entrada.destino.lng, entrada.destino.lat)]


def _restricoes(nivel: int | str, perfil: PerfilAcessibilidade) -> dict[str, Any]:
    """'any' significa sem limite: o campo é omitido, porque o ORS rejeita o texto
    'any' com 400 (código 2002)."""
    limites = {"maximum_incline": nivel, "maximum_sloped_kerb": perfil.guia_max_m}
    return {
        **{campo: valor for campo, valor in limites.items() if valor != "any"},
        "minimum_width": perfil.largura_min_m,
        "surface_type": "cobblestone:flattened",
        "smoothness_type": "good",
    }


def _deslocar(ponto: tuple[float, float], dx_m: float, dy_m: float) -> tuple[float, float]:
    x, y = PROJ_4326_31983.transform(*ponto)
    return PROJ_31983_4326.transform(x + dx_m, y + dy_m)


def _distancia_pontos_m(a: tuple[float, float], b: tuple[float, float]) -> float:
    return math.dist(PROJ_4326_31983.transform(*a), PROJ_4326_31983.transform(*b))


def _coords_alcancaveis(
    cliente: OrsClient, coords: list[tuple[float, float]], perfil: PerfilAcessibilidade
) -> list[tuple[float, float]] | None:
    """Origem e destino que o ORS consegue ligar, depois de um `sem_rota`.

    O ORS prende o ponto à via mais próxima, que pode ser uma calçada solta, sem ligação com
    o resto da malha: aí nenhum nível de inclinação resolve. Devolve `coords` se o problema é
    só a exigência; senão, a versão com uma das pontas deslocada `_DESLOCAMENTO_M` que dá a
    rota mais curta; `None` se nenhuma liga."""

    def distancia(tentativa: list[tuple[float, float]]) -> float | None:
        try:
            resposta = cliente.rota(
                tentativa,
                restricoes=_restricoes("any", perfil),
                evitar_degraus=perfil.evitar_degraus,
                avoid_polygons=None,
            )
        except OrsErro:
            return None
        return resposta["features"][0]["properties"]["summary"]["distance"]

    if distancia(coords) is not None:
        return coords

    origem, destino = coords
    m = _DESLOCAMENTO_M
    desvios = [(0, m), (m, 0), (0, -m), (-m, 0)]
    tentativas = [[_deslocar(origem, *d), destino] for d in desvios]
    tentativas += [[origem, _deslocar(destino, *d)] for d in desvios]
    with ThreadPoolExecutor(max_workers=4) as executor:
        distancias = list(executor.map(distancia, tentativas))
    ligadas = [(d, i) for i, d in enumerate(distancias) if d is not None]
    return tentativas[min(ligadas)[1]] if ligadas else None


def _linha_da_resposta(resposta: dict[str, Any]) -> LineString:
    coordenadas = resposta["features"][0]["geometry"]["coordinates"]
    return LineString([(ponto[0], ponto[1]) for ponto in coordenadas])


def _tentar_nivel(
    db: Session,
    cliente: OrsClient,
    coords: list[tuple[float, float]],
    perfil: PerfilAcessibilidade,
    nivel: int | str,
) -> _ResultadoOrs | None:
    """Uma tentativa completa (1 ou 2 passadas) num nível de exigência.

    Devolve `None` quando o ORS não achou rota nesse nível (1ª ou 2ª
    passada) — sinal para `calcular()` tentar o próximo nível. Levanta
    `_OrsIndisponivel` quando o ORS falhou por outro motivo (cota,
    indisponibilidade, entrada rejeitada) — sinal para abandonar o ORS de
    vez e cair para pgRouting."""
    restricoes = _restricoes(nivel, perfil)

    try:
        resposta = cliente.rota(
            coords, restricoes=restricoes, evitar_degraus=perfil.evitar_degraus, avoid_polygons=None
        )
    except OrsErro as erro:
        if erro.codigo == "sem_rota":
            return None
        raise _OrsIndisponivel(erro) from erro

    linha = _linha_da_resposta(resposta)
    corredor_atual = corredor(linha, largura_m=50.0)
    barreiras = barreiras_no_corredor(db, corredor_atual)
    poligonos = poligonos_para_evitar(barreiras, linha)

    if poligonos is None:
        dificulta = [b for b in barreiras if b.severidade == "dificulta"]
        return _ResultadoOrs(
            resposta=resposta, linha=linha, corredor=corredor_atual, barreiras_dificulta=dificulta
        )

    try:
        resposta_2 = cliente.rota(
            coords,
            restricoes=restricoes,
            evitar_degraus=perfil.evitar_degraus,
            avoid_polygons=poligonos,
        )
    except OrsErro as erro:
        if erro.codigo == "sem_rota":
            return None
        raise _OrsIndisponivel(erro) from erro

    linha_2 = _linha_da_resposta(resposta_2)
    corredor_2 = corredor(linha_2, largura_m=50.0)
    barreiras_2 = barreiras_no_corredor(db, corredor_2)
    dificulta_2 = [b for b in barreiras_2 if b.severidade == "dificulta"]
    return _ResultadoOrs(
        resposta=resposta_2, linha=linha_2, corredor=corredor_2, barreiras_dificulta=dificulta_2
    )


def _direcao_do_tipo_ors(tipo: int | None) -> str:
    if tipo in _TIPOS_ESQUERDA:
        return "vire_esquerda"
    if tipo in _TIPOS_DIREITA:
        return "vire_direita"
    return "siga"


def _passos_brutos_do_ors(
    resposta: dict[str, Any],
) -> tuple[list[PassoBruto], list[tuple[int, int]]]:
    """`PassoBruto` (mesmo formato do fallback pgRouting) para cada `step`
    de cada `segment` do ORS, mais a faixa `(inicio, fim)` de índices em
    `geometry.coordinates` de cada um (usada por `_extras_steepness_do_ors`
    para casar a declividade do trecho). Passos degenerados (way_points com
    início == fim, como o "chegou ao destino" final) são descartados: não
    correspondem a nenhum deslocamento real."""
    propriedades = resposta["features"][0]["properties"]
    coordenadas = resposta["features"][0]["geometry"]["coordinates"]

    passos: list[PassoBruto] = []
    faixas: list[tuple[int, int]] = []
    ordem = 1
    for segmento in propriedades["segments"]:
        for passo in segmento["steps"]:
            inicio, fim = passo["way_points"]
            if inicio == fim:
                continue
            trecho = [(ponto[0], ponto[1]) for ponto in coordenadas[inicio : fim + 1]]
            if len(trecho) < 2:
                continue
            passos.append(
                PassoBruto(
                    ordem=ordem,
                    instrucao=passo.get("instruction", ""),
                    distancia_m=float(passo["distance"]),
                    direcao=_direcao_do_tipo_ors(passo.get("type")),
                    geometria=LineString(trecho),
                    is_degrau=False,
                    kerb_transponivel=None,
                    arestas=[],
                )
            )
            faixas.append((inicio, fim))
            ordem += 1
    return passos, faixas


def _extras_steepness_do_ors(
    resposta: dict[str, Any], faixas: list[tuple[int, int]]
) -> list[int | None]:
    """Pior classe de steepness (-5..5, em módulo) que cada passo toca em
    `extras.steepness.values` (índices na geometria completa da rota): a classe
    dominante esconderia um pico curto. `None` quando o ORS não devolveu
    `extras.steepness` (fixture sem esse campo) ou nenhuma faixa sobrepõe —
    `enriquecer_passos` cai para o GeoSampa nesse caso."""
    extras = resposta["features"][0]["properties"].get("extras", {})
    valores = extras.get("steepness", {}).get("values", [])

    resultado: list[int | None] = []
    for inicio, fim in faixas:
        pior_classe: int | None = None
        for v_inicio, v_fim, classe in valores:
            toca = min(fim, v_fim) > max(inicio, v_inicio)
            if toca and (pior_classe is None or abs(classe) > abs(pior_classe)):
                pior_classe = classe
        resultado.append(pior_classe)
    return resultado


def _mensagem_exigencia_relaxada(pedido: int | str, atendido: int | str) -> str:
    if atendido == "any":
        return (
            f"Não encontramos rota respeitando inclinação de até {pedido}%; esta rota "
            "pode ter trechos mais íngremes que o pedido."
        )
    return (
        f"Não encontramos rota com inclinação até {pedido}%. "
        f"Nos dados disponíveis, esta rota chega a até {atendido}%."
    )


def _avisos_ponto_ajustado(
    pedidas: list[tuple[float, float]], usadas: list[tuple[float, float]], linha: LineString
) -> list[Aviso]:
    """Um aviso por ponta deslocada, com a distância até onde a rota de fato começa ou termina."""
    avisos: list[Aviso] = []
    pontas = (("partida", "começa", 0), ("chegada", "termina", -1))
    for nome, verbo, i in pontas:
        if pedidas[i] == usadas[i]:
            continue
        metros = _distancia_pontos_m(pedidas[i], linha.coords[i])
        avisos.append(
            Aviso(
                tipo="ponto_ajustado",
                mensagem=(
                    f"Não achamos caminho acessível a partir do ponto exato de {nome}. A rota "
                    f"{verbo} a cerca de {metros:.0f} m dele, e esse trecho não foi avaliado."
                ),
            )
        )
    return avisos


def _passos_acima(passos: list[Passo], limite: int) -> list[Passo]:
    return [p for p in passos if p.declividade_pct is not None and p.declividade_pct > limite]


def _mensagem_trecho_ingreme(pedido: int, acima: list[Passo]) -> str:
    ordens = ", ".join(str(p.ordem) for p in acima)
    onde = f"no passo {ordens}" if len(acima) == 1 else f"nos passos {ordens}"
    maior = f"{max(p.declividade_pct for p in acima):g}".replace(".", ",")
    return (
        f"Inclinação acima do pedido (até {pedido}%) {onde}. O maior valor é de cerca de "
        f"{maior}%. Pode ser íngreme demais para fazer sem ajuda."
    )


def calcular(db: Session, entrada: RotaIn, cliente: OrsClient, agora: datetime) -> RotaOut:
    perfil = entrada.perfil
    coords = _coords(entrada)

    linha_provisoria = LineString(
        [(entrada.origem.lng, entrada.origem.lat), (entrada.destino.lng, entrada.destino.lat)]
    )
    corredor_provisorio = corredor(linha_provisoria, largura_m=50.0)
    hash_prov = hash_barreiras(db, corredor_provisorio)
    chave_cache = cache_rota.chave(entrada, hash_prov)

    em_cache = cache_rota.obter(db, chave_cache, agora)
    if em_cache is not None:
        return em_cache

    pedido = perfil.inclinacao_max
    resultado_ors: _ResultadoOrs | None = None
    nivel_atendido: int | str | None = None
    erro_ors_motivo: OrsErro | None = None

    coords_usadas = coords
    niveis = list(_niveis_a_partir(pedido))
    alcance_conferido = False
    while niveis:
        nivel = niveis.pop(0)
        try:
            resultado_ors = _tentar_nivel(db, cliente, coords_usadas, perfil, nivel)
        except _OrsIndisponivel as falha:
            erro_ors_motivo = falha.erro
            resultado_ors = None
            break
        if resultado_ors is not None:
            nivel_atendido = nivel
            break
        if not alcance_conferido:
            alcance_conferido = True
            alcancaveis = _coords_alcancaveis(cliente, coords, perfil)
            if alcancaveis is None:
                break  # nenhum nível ligaria estes pontos
            if alcancaveis != coords:
                coords_usadas = alcancaveis
                niveis.insert(0, nivel)

    avisos: list[Aviso] = []

    if resultado_ors is not None:
        motor = "fixture" if isinstance(cliente, OrsFixtureClient) else "ors"
        passos_brutos, faixas = _passos_brutos_do_ors(resultado_ors.resposta)
        extras_steepness = _extras_steepness_do_ors(resultado_ors.resposta, faixas)
        barreiras_dificulta = resultado_ors.barreiras_dificulta
        linha_final = resultado_ors.linha
        corredor_final = resultado_ors.corredor
        avisos.extend(_avisos_ponto_ajustado(coords, coords_usadas, linha_final))
    else:
        rota_bruta = rota_pgrouting(db, entrada.origem, entrada.destino)
        if rota_bruta is None:
            raise RotaNaoEncontrada(erro_ors=erro_ors_motivo)

        passos_brutos = instrucoes(db, rota_bruta)
        extras_steepness = None
        linha_final = rota_bruta.geometria
        corredor_final = corredor(linha_final, largura_m=50.0)
        barreiras_do_corredor = barreiras_no_corredor(db, corredor_final)
        barreiras_dificulta = [b for b in barreiras_do_corredor if b.severidade == "dificulta"]
        motor = "pgrouting"
        # o fallback determinístico não gradua por inclinação (custo binário
        # acessível/bloqueado, já materializado pelo ETL): 'any' é o valor
        # honesto — não há como afirmar que o nível pedido foi respeitado.
        nivel_atendido = "any"

    passos, avisos_enriquecimento, fontes = enriquecer_passos(
        db, passos_brutos, barreiras_dificulta, extras_steepness
    )
    avisos.extend(avisos_enriquecimento)

    # o nível do ORS vale pela estimativa dele: um passo acima dele tira a garantia
    if isinstance(nivel_atendido, int) and _passos_acima(passos, nivel_atendido):
        nivel_atendido = "any"
    acima = _passos_acima(passos, pedido) if isinstance(pedido, int) else []
    if acima:
        avisos.append(
            Aviso(tipo="trecho_ingreme", mensagem=_mensagem_trecho_ingreme(pedido, acima))
        )

    # com passo acima do pedido, o aviso de inclinação já explica; "não encontramos" seria falso
    if nivel_atendido != pedido and not acima:
        avisos.append(
            Aviso(
                tipo="exigencia_relaxada",
                mensagem=_mensagem_exigencia_relaxada(pedido, nivel_atendido),
            )
        )
    if motor == "pgrouting":
        avisos.append(Aviso(tipo="motor_fallback", mensagem=_MENSAGEM_MOTOR_FALLBACK))

    velocidade_ms = perfil.velocidade_kmh * 1000.0 / 3600.0
    passos_com_duracao = [
        passo.model_copy(update={"duracao_s": passo.distancia_m / velocidade_ms})
        for passo in passos
    ]
    distancia_total = sum(passo.distancia_m for passo in passos_com_duracao)
    duracao_total = distancia_total / velocidade_ms

    saida = RotaOut(
        passos=passos_com_duracao,
        distancia_m=distancia_total,
        duracao_s=duracao_total,
        avisos=avisos,
        nivel_exigencia_atendido=nivel_atendido,
        motor=motor,
        fontes=sorted(fontes),
        geometria=mapping(linha_final),
        cache=False,
    )

    cache_rota.guardar(db, chave_cache, saida, regiao=corredor_final, agora=agora)
    return saida
