
"""Mais testes de GeolocalizacaoService: fallback pelo Nominatim, cache,
falha de rede, gravação no professor e buscas do mapa (sem rede: tudo que
sai para a internet é mockado)."""
from unittest.mock import patch

import requests

from models import db, User
from services.base_service import CacheService
from services.geolocalizacao_service import GeolocalizacaoService, CACHE_PREFIXO

G = 'services.geolocalizacao_service'


class _Resp:
    def __init__(self, status_code, corpo):
        self.status_code = status_code
        self._corpo = corpo

    def json(self):
        return self._corpo


def _professor(username, lat=None, lng=None, cidade=None, uf=None, cep=None, visivel=True):
    u = User(username=username, email=f'{username}@teste.com', tipo_usuario='professor',
             professor_visivel_no_mapa=visivel, professor_latitude=lat, professor_longitude=lng,
             professor_cidade=cidade, professor_uf=uf, endereco_cep=cep)
    u.set_password('123456')
    db.session.add(u)
    db.session.commit()
    return u


class TestNominatim:
    def test_encontrado(self):
        with patch(f'{G}.requests.get', return_value=_Resp(200, [{'lat': '-23.5', 'lon': '-46.6'}])):
            assert GeolocalizacaoService._nominatim({'city': 'São Paulo'}) == (-23.5, -46.6)

    def test_lista_vazia_ou_erro(self):
        with patch(f'{G}.requests.get', return_value=_Resp(200, [])):
            assert GeolocalizacaoService._nominatim({'city': 'X'}) is None
        with patch(f'{G}.requests.get', return_value=_Resp(500, None)):
            assert GeolocalizacaoService._nominatim({'city': 'X'}) is None


class TestGeocodificarCep:
    def test_cep_invalido(self, app):
        assert GeolocalizacaoService.geocodificar_cep('123') is None

    def test_resultado_em_cache(self, app):
        guardado = {'lat': 1.0, 'lng': 2.0, 'cidade': 'A', 'uf': 'SC'}
        CacheService.set(f'{CACHE_PREFIXO}89251000', guardado, 60)
        with patch(f'{G}.requests.get') as get:
            assert GeolocalizacaoService.geocodificar_cep('89251-000') == guardado
        get.assert_not_called()

    def test_fallback_rua_depois_cidade(self, app):
        endereco = {'street': 'Rua X', 'city': 'Jaraguá do Sul', 'state': 'SC'}
        with patch.object(GeolocalizacaoService, '_brasilapi', return_value=(None, endereco)), \
                patch.object(GeolocalizacaoService, '_nominatim', side_effect=[None, (-26.4, -49.0)]) as nom:
            r = GeolocalizacaoService.geocodificar_cep('89251001')
        assert r == {'lat': -26.4, 'lng': -49.0, 'cidade': 'Jaraguá do Sul', 'uf': 'SC'}
        assert nom.call_count == 2
        assert 'street' in nom.call_args_list[0].args[0]
        assert 'street' not in nom.call_args_list[1].args[0]

    def test_falha_de_rede_nao_grava_cache(self, app):
        with patch.object(GeolocalizacaoService, '_brasilapi', side_effect=requests.ConnectionError('off')):
            assert GeolocalizacaoService.geocodificar_cep('89251002') is None
        assert CacheService.get(f'{CACHE_PREFIXO}89251002') is None


class TestAtualizarProfessor:
    def test_com_resultado(self, app):
        p = _professor('geo1', cep='89251000')
        r = {'lat': -26.4, 'lng': -49.0, 'cidade': 'Jaraguá do Sul', 'uf': 'SC'}
        with patch.object(GeolocalizacaoService, 'geocodificar_cep', return_value=r):
            assert GeolocalizacaoService.atualizar_geolocalizacao_professor(p) is True
        assert (p.professor_latitude, p.professor_cidade, p.professor_uf) == (-26.4, 'Jaraguá do Sul', 'SC')
        assert p.professor_geo_atualizado_em is not None

    def test_sem_resultado_limpa_coordenadas(self, app):
        p = _professor('geo2', lat=1.0, lng=2.0, cidade='A', uf='SC', cep='00000000')
        with patch.object(GeolocalizacaoService, 'geocodificar_cep', return_value=None):
            assert GeolocalizacaoService.atualizar_geolocalizacao_professor(p) is False
        assert p.professor_latitude is None and p.professor_cidade is None

    def test_geocodificar_pendentes(self, app):
        _professor('geo3', cep='89251000')
        _professor('geo4', cep='89251003')
        _professor('geo5', cep='89251004', lat=1.0, lng=1.0)   # já tem coordenadas
        _professor('geo6', cep='89251005', visivel=False)      # fora do mapa
        with patch.object(GeolocalizacaoService, 'atualizar_geolocalizacao_professor',
                          side_effect=[True, False]) as atualizar, \
                patch(f'{G}.time.sleep') as dormir:
            assert GeolocalizacaoService.geocodificar_pendentes() == 1
        assert atualizar.call_count == 2
        assert dormir.call_count == 2


class TestBuscasDoMapa:
    def test_area_clusters_e_por_id(self, app):
        a = _professor('m1', lat=-26.40, lng=-49.00, cidade='Jaraguá do Sul', uf='SC')
        b = _professor('m2', lat=-26.41, lng=-49.01, cidade='Jaraguá do Sul', uf='SC')
        _professor('m3', lat=-23.5, lng=-46.6, cidade='São Paulo', uf='SP')

        na_area = GeolocalizacaoService.professores_na_area(-27, -50, -26, -48)
        assert {p.id for p in na_area} == {a.id, b.id}

        clusters = GeolocalizacaoService.clusters_na_area(-27, -50, -26, -48, zoom=4)
        assert sum(c['total'] for c in clusters) == 2
        assert clusters[0]['id_se_unico'] == min(a.id, b.id)

        assert GeolocalizacaoService.professores_por_id([]) == []
        assert [p.id for p in GeolocalizacaoService.professores_por_id([a.id])] == [a.id]

    def test_buscar_por_cidade_com_e_sem_uf(self, app):
        _professor('c1', lat=1.0, lng=1.0, cidade='Bom Jesus', uf='RS')
        _professor('c2', lat=2.0, lng=2.0, cidade='Bom Jesus', uf='PI')
        assert len(GeolocalizacaoService.buscar_por_cidade(' bom jesus ')) == 2
        so_rs = GeolocalizacaoService.buscar_por_cidade('Bom Jesus', uf='rs')
        assert [p.professor_uf for p in so_rs] == ['RS']
