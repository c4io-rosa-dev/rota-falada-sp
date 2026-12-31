"""Alcance no ORS: nível 'any' e pontos presos em calçada isolada (sem banco)."""

from shapely.geometry import LineString

from app.schemas.rota import PerfilAcessibilidade
from app.services.ors_client import OrsErro
from app.services.rota import _avisos_ponto_ajustado, _coords_alcancaveis, _restricoes

ORIGEM, DESTINO = (-46.6124598, -23.6022063), (-46.6082618, -23.609669)
PERFIL = PerfilAcessibilidade()


class _Cliente:
    def __init__(self, distancia_de):
        self.distancia_de = distancia_de

    def rota(self, coords, *, restricoes, evitar_degraus, avoid_polygons):
        distancia = self.distancia_de(*coords)
        if distancia is None:
            raise OrsErro("sem_rota")
        return {"features": [{"properties": {"summary": {"distance": distancia}}}]}


def test_any_e_omitido_do_pedido_ao_ors():
    perfil = PerfilAcessibilidade(guia_max_m="any")
    assert "any" not in _restricoes("any", perfil).values()
    assert _restricoes(6, PERFIL)["maximum_incline"] == 6


def test_pontos_ligados_ficam_como_estao():
    coords = [ORIGEM, DESTINO]
    assert _coords_alcancaveis(_Cliente(lambda o, d: 900.0), coords, PERFIL) == coords


def test_origem_isolada_vai_para_o_desvio_de_rota_mais_curta():
    def distancia_de(o, d):
        if o[0] < ORIGEM[0] - 1e-4:  # oeste
            return 1108.0
        return 1151.0 if o[1] > ORIGEM[1] + 1e-4 else None  # norte

    usadas = _coords_alcancaveis(_Cliente(distancia_de), [ORIGEM, DESTINO], PERFIL)
    assert usadas[0][0] < ORIGEM[0] and usadas[1] == DESTINO
    avisos = _avisos_ponto_ajustado([ORIGEM, DESTINO], usadas, LineString(usadas))
    assert [a.tipo for a in avisos] == ["ponto_ajustado"]
    assert "partida" in avisos[0].mensagem and "25 m" in avisos[0].mensagem


def test_nenhum_desvio_liga():
    assert _coords_alcancaveis(_Cliente(lambda o, d: None), [ORIGEM, DESTINO], PERFIL) is None
