"""Entitlement HQ/lossless: parsing provado, sem default falso.

Regressão do relato "plano padrão, MP3 128, can_stream_hq/lossless
false, country vazio" numa conta com HQ: campo ausente/renomeado ou
sessão antiga/OAuth não pode virar "Padrão" como fato, os campos
aninhados ``*_sound_quality`` da resposta real contam como prova, e
fallback de qualidade no download avisa em vez de cair em silêncio.
"""

from __future__ import annotations

import json
import os

import httpx
import pytest

from deezer_dl.api import auth, gateway
from deezer_dl.api.models import Faixa
from deezer_dl.cli import atalho as atalho_mod
from deezer_dl.cli import login as login_mod
from deezer_dl.cli import main as cli_main
from deezer_dl.configuracao.settings import Settings
from deezer_dl.downloads.downloader import aviso_fallback, baixar_faixa, planejar_album
from deezer_dl.tags.escrita import ler_comentario

MP3_SAMPLE = (b"\xff\xfb\x90\x00" + b"\x00" * 413) * 20


def _usuario(opcoes: dict, **extra) -> gateway.UsuarioGateway:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "error": [],
                "results": {
                    "checkForm": "tok",
                    **extra,
                    "USER": {"USER_ID": 42, "BLOG_NAME": "Eduardo", "OPTIONS": opcoes},
                },
            },
        )

    gw = gateway.ClienteGateway("arl-teste", transporte=httpx.MockTransport(handler))
    return gw.get_user_data()


def test_entitlement_plano_hq_e_lossless():
    usuario = _usuario(
        {
            "license_token": "lt",
            "web_hq": True,
            "mobile_hq": False,
            "web_lossless": True,
            "mobile_lossless": False,
            "license_country": "BR",
        }
    )
    assert usuario.can_stream_hq is True
    assert usuario.can_stream_lossless is True
    assert usuario.country == "BR"


def test_entitlement_so_aninhado_prova_hq_e_lossless():
    # Resposta real também traz *_sound_quality{high,lossless}; se os
    # planos vierem ausentes/false, o aninhado true prova o direito.
    usuario = _usuario(
        {
            "license_token": "lt",
            "web_hq": False,
            "mobile_hq": False,
            "web_sound_quality": {"standard": True, "high": True, "lossless": False},
            "mobile_sound_quality": {"standard": True, "high": False, "lossless": True},
            "license_country": "BR",
        }
    )
    assert usuario.can_stream_hq is True
    assert usuario.can_stream_lossless is True
    assert usuario.country == "BR"


def test_entitlement_tudo_false_provado_e_padrao():
    usuario = _usuario(
        {
            "license_token": "lt",
            "web_hq": False,
            "mobile_hq": False,
            "web_lossless": False,
            "mobile_lossless": False,
            "web_sound_quality": {"high": False, "lossless": False},
            "mobile_sound_quality": {"high": False, "lossless": False},
            "license_country": "BR",
        },
        OFFER_ID=0,
        OFFER_NAME="Deezer Free",
    )
    assert usuario.can_stream_hq is False
    assert usuario.can_stream_lossless is False
    assert usuario.offer_name == "Deezer Free"
    assert auth.rotulo_plano(usuario.can_stream_hq, usuario.can_stream_lossless) == ("Padrão (MP3 128 kbps)")


def test_entitlement_ausente_e_desconhecido_nao_padrao():
    usuario = _usuario({"license_token": "lt"})
    assert usuario.can_stream_hq is None
    assert usuario.can_stream_lossless is None
    assert usuario.country == ""
    rotulo = auth.rotulo_plano(usuario.can_stream_hq, usuario.can_stream_lossless)
    assert rotulo.startswith("não confirmado")
    assert "128" not in rotulo


def test_entitlement_parcial_nao_prova_false():
    # Só web false, mobile ausente: não dá para afirmar plano padrão.
    usuario = _usuario({"license_token": "lt", "web_hq": False, "web_lossless": False})
    assert usuario.can_stream_hq is None
    assert usuario.can_stream_lossless is None


def test_sessao_antiga_sem_campos_e_desconhecida(tmp_path):
    pasta = str(tmp_path)
    destino = os.path.join(pasta, "credentials.json")
    os.makedirs(pasta, exist_ok=True)
    with open(destino, "w", encoding="utf-8") as fh:
        json.dump({"arl": "arl-teste", "metodo": "arl", "nome": "Eduardo"}, fh)
    estado = auth.estado_login(pasta)
    assert estado["can_stream_hq"] is None
    assert estado["can_stream_lossless"] is None
    assert estado["country"] == ""
    assert str(estado["plano"]).startswith("não confirmado")
    assert estado["entitlement_confirmado"] is False


def test_sessao_explicita_false_e_roundtrip_null(tmp_path):
    pasta = str(tmp_path)
    auth.salvar_sessao(
        auth.Sessao(arl="a", metodo="arl", can_stream_hq=False, can_stream_lossless=False, country="BR"),
        pasta,
    )
    estado = auth.estado_login(pasta)
    assert estado["plano"] == "Padrão (MP3 128 kbps)"
    assert estado["entitlement_confirmado"] is True

    auth.salvar_sessao(auth.Sessao(arl="a", metodo="oauth"), pasta)
    relida = auth.ler_sessao(pasta)
    assert relida.can_stream_hq is None
    assert relida.can_stream_lossless is None


def test_login_oauth_guarda_pais_sem_inventar_entitlement(tmp_path, monkeypatch):
    class FakeCliente:
        def __init__(self, *args, **kwargs):
            pass

        def usuario(self):
            return {"id": 7, "name": "Eduardo", "country": "BR"}

    monkeypatch.setattr("deezer_dl.api.cliente.ClienteDeezer", FakeCliente)
    sessao = login_mod._validar_e_guardar("token-teste", "app", str(tmp_path), "oauth")
    assert sessao.country == "BR"
    assert sessao.can_stream_hq is None
    assert sessao.can_stream_lossless is None
    assert login_mod._resumo_plano(sessao).startswith("não confirmado")


def test_login_arl_preserva_desconhecido(tmp_path):
    sessao = login_mod._salvar_sessao_arl(
        "arl-teste", {"id": "7", "name": "Eduardo"}, str(tmp_path), metodo="arl"
    )
    assert sessao.can_stream_hq is None
    assert sessao.can_stream_lossless is None


def test_auth_reconfirma_e_corrige_sessao_antiga(tmp_path, monkeypatch, capsys):
    pasta = str(tmp_path)
    auth.salvar_sessao(
        auth.Sessao(
            arl="arl-teste",
            metodo="arl",
            nome="Eduardo",
            can_stream_hq=False,
            can_stream_lossless=False,
            country="",
        ),
        pasta,
    )

    class FakeCliente:
        def __init__(self, *args, **kwargs):
            pass

        def validar_arl_completo(self, arl):
            assert arl == "arl-teste"
            return {
                "id": "42",
                "name": "Eduardo",
                "can_stream_hq": True,
                "can_stream_lossless": False,
                "country": "BR",
                "offer_name": "Deezer Premium",
            }

    monkeypatch.setattr("deezer_dl.cli.ClienteDeezer", FakeCliente)
    monkeypatch.setenv("DEEZER_DL_ULTRA_CONFIG_DIR", pasta)
    assert cli_main(["auth"]) == 0
    saida = capsys.readouterr().out
    assert "HQ (MP3 320 kbps)" in saida
    assert "BR" in saida
    assert "Padrão" not in saida
    relida = auth.ler_sessao(pasta)
    assert relida.can_stream_hq is True
    assert relida.country == "BR"
    assert relida.offer_name == "Deezer Premium"


def test_auth_sem_rede_mostra_guardado_sem_inventar(tmp_path, monkeypatch, capsys):
    pasta = str(tmp_path)
    auth.salvar_sessao(auth.Sessao(arl="arl-teste", metodo="arl", nome="Eduardo"), pasta)

    class FakeCliente:
        def __init__(self, *args, **kwargs):
            pass

        def validar_arl_completo(self, arl):
            raise ConnectionError("sem rede")

    monkeypatch.setattr("deezer_dl.cli.ClienteDeezer", FakeCliente)
    monkeypatch.setenv("DEEZER_DL_ULTRA_CONFIG_DIR", pasta)
    assert cli_main(["auth", "--json"]) == 0
    dados = json.loads(capsys.readouterr().out)
    assert dados["can_stream_hq"] is None
    assert dados["can_stream_lossless"] is None
    assert dados["country"] == ""
    assert dados["plano"].startswith("não confirmado")
    assert "não foi possível confirmar" in dados["validacao"]


def test_aviso_fallback_so_quando_abaixo_do_pedido():
    assert aviso_fallback(2, "FLAC 16bit/44,1kHz", "FLAC") == ""
    assert aviso_fallback(1, "MP3 320 kbps", "MP3") == ""
    assert aviso_fallback(0, "MP3 128 kbps", "MP3") == ""
    aviso = aviso_fallback(1, "MP3 128 kbps", "MP3")
    assert "pedido MP3 320 kbps" in aviso
    assert "entregue MP3 128 kbps" in aviso
    assert "FLAC" in aviso_fallback(2, "MP3 320 kbps", "MP3")


class _ClienteFake:
    tem_arl = True

    def __init__(self, rotulo: str):
        self.rotulo = rotulo

    def baixar_stream_completo(self, faixa, *, qualidade, allow_fallback):
        return MP3_SAMPLE, self.rotulo, ".mp3", "MP3"


def test_download_fallback_avisa_e_comment_real(tmp_path):
    settings = Settings(directory=str(tmp_path / "dl"), quality=1, lyrics=False)
    faixa = Faixa(id="1", titulo="Faixa", artista="Artista", album="Álbum", numero=1)
    resultado = baixar_faixa(settings, _ClienteFake("MP3 128 kbps"), faixa, str(tmp_path / "dl"))
    assert resultado.qualidade_real == "MP3 128 kbps"
    assert "fallback de qualidade" in resultado.aviso
    comentario = ler_comentario(resultado.caminho)
    assert "MP3 128 kbps" in comentario
    assert "320" not in comentario
    # Pasta planejada não promete o teto pedido.
    plano = planejar_album(settings, None, [faixa])
    assert "320" not in plano.pasta
    assert "[" not in os.path.basename(plano.pasta)


def test_download_hq_sem_aviso(tmp_path):
    settings = Settings(directory=str(tmp_path / "dl"), quality=1, lyrics=False)
    faixa = Faixa(id="2", titulo="Faixa", artista="Artista", album="Álbum", numero=1)
    # A amostra MP3 sonda 128 kbps; sem sonda confiável do rotulo, o
    # aviso compara com a qualidade real final -- aqui forçamos o
    # caminho sem fallback pedindo 128 e entregando 128.
    settings.quality = 0
    resultado = baixar_faixa(settings, _ClienteFake("MP3 128 kbps"), faixa, str(tmp_path / "dl"))
    assert resultado.aviso == ""


def test_atalho_resumo_traz_aviso_fallback():
    atalho_mod._CONTAGEM.update({"baixadas": 0, "existentes": 0, "falhas": 0})
    atalho_mod._ITENS.clear()
    faixa = Faixa(id="1", titulo="Faixa", artista="Artista")

    class Resultado:
        pass

    resultado = Resultado()
    resultado.faixa = faixa
    resultado.erro = ""
    resultado.pulada = False
    resultado.qualidade_real = "MP3 128 kbps"
    resultado.aviso = aviso_fallback(1, "MP3 128 kbps", "MP3")
    atalho_mod.registrar([resultado])
    resumo = atalho_mod.resumo_texto()
    assert "Aviso: Artista — Faixa" in resumo
    assert "fallback de qualidade" in resumo
    dados = json.loads(atalho_mod.resumo_json())
    assert dados["itens"][0]["aviso"] == resultado.aviso
    atalho_mod._CONTAGEM.update({"baixadas": 0, "existentes": 0, "falhas": 0})
    atalho_mod._ITENS.clear()


@pytest.mark.parametrize("qualidade", [1, 2])
def test_resolve_sem_stream_dica_tri_state(qualidade):
    def handler(request: httpx.Request) -> httpx.Response:
        metodo = request.url.params.get("method", "")
        if metodo == "deezer.getUserData":
            return httpx.Response(
                200,
                json={
                    "error": [],
                    "results": {
                        "checkForm": "tok",
                        "USER": {
                            "USER_ID": 42,
                            "OPTIONS": {"license_token": "lt", "license_country": "BR"},
                        },
                    },
                },
            )
        return httpx.Response(404)

    gw = gateway.ClienteGateway("arl-teste", transporte=httpx.MockTransport(handler))
    gw.get_user_data()
    gw.get_track_url = lambda token, formato, **_kw: None  # type: ignore[method-assign]
    with pytest.raises(Exception, match="não confirmado"):
        gw.resolve_stream_url({"SNG_ID": "1", "TRACK_TOKEN": "tt"}, qualidade, allow_fallback=False)


def test_sessao_antiga_false_sem_marcador_e_desconhecida(tmp_path):
    # Arquivo gravado antes do tri-state: false pode ser o default
    # antigo (OAuth ou parsing sem aninhados), não negação provada.
    pasta = str(tmp_path)
    with open(os.path.join(pasta, "credentials.json"), "w", encoding="utf-8") as fh:
        json.dump(
            {
                "arl": "arl-teste",
                "metodo": "arl",
                "nome": "Eduardo",
                "can_stream_hq": False,
                "can_stream_lossless": True,
                "country": "",
            },
            fh,
        )
    estado = auth.estado_login(pasta)
    assert estado["can_stream_hq"] is None
    assert estado["can_stream_lossless"] is True  # true antigo é prova
    assert estado["plano"] == "Lossless (FLAC)"


def test_atualizar_entitlement_sem_pais_nao_vira_id():
    sessao = auth.Sessao(arl="a", metodo="arl", country="BR", offer_name="Premium")
    auth.atualizar_entitlement(sessao, {"id": "42", "name": "Eduardo"})
    assert sessao.country == "BR"
    assert sessao.offer_name == "Premium"
    assert sessao.usuario_id == "42"
    assert sessao.nome == "Eduardo"


def test_auth_nao_restaura_sessao_apos_logout(tmp_path, monkeypatch, capsys):
    pasta = str(tmp_path)
    auth.salvar_sessao(auth.Sessao(arl="arl-teste", metodo="arl", nome="Eduardo"), pasta)

    class FakeCliente:
        def __init__(self, *args, **kwargs):
            pass

        def validar_arl_completo(self, arl):
            auth.logout(pasta)  # logout em outro terminal na espera
            return {"id": "42", "can_stream_hq": True, "country": "BR"}

    monkeypatch.setattr("deezer_dl.cli.ClienteDeezer", FakeCliente)
    monkeypatch.setenv("DEEZER_DL_ULTRA_CONFIG_DIR", pasta)
    assert cli_main(["auth", "--json"]) == 1
    dados = json.loads(capsys.readouterr().out)
    assert dados["logado"] is False
    assert not os.path.isfile(os.path.join(pasta, "credentials.json"))


def test_entitlement_valores_texto_e_numero():
    usuario = _usuario(
        {
            "license_token": "lt",
            "web_hq": "true",
            "mobile_lossless": 1,
            "license_country": "BR",
        }
    )
    assert usuario.can_stream_hq is True
    assert usuario.can_stream_lossless is True
    estranho = _usuario({"license_token": "lt", "web_hq": "talvez", "mobile_hq": 7})
    assert estranho.can_stream_hq is None


def test_aviso_fallback_rotulo_desconhecido_sem_falso_sucesso():
    aviso = aviso_fallback(2, "qualidade desconhecida", "")
    assert "não provada" in aviso
    assert "sem falso sucesso" in aviso


@pytest.mark.parametrize(
    ("qualidade", "trecho"),
    [(2, "não tem lossless confirmado"), (1, "não tem HQ confirmado")],
)
def test_resolve_sem_stream_dica_false_provado(qualidade, trecho):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "error": [],
                "results": {
                    "checkForm": "tok",
                    "USER": {
                        "USER_ID": 42,
                        "OPTIONS": {
                            "license_token": "lt",
                            "web_hq": False,
                            "mobile_hq": False,
                            "web_lossless": False,
                            "mobile_lossless": False,
                            "license_country": "BR",
                        },
                    },
                },
            },
        )

    gw = gateway.ClienteGateway("arl-teste", transporte=httpx.MockTransport(handler))
    gw.get_user_data()
    gw.get_track_url = lambda token, formato, **_kw: None  # type: ignore[method-assign]
    with pytest.raises(Exception, match=trecho):
        gw.resolve_stream_url({"SNG_ID": "1", "TRACK_TOKEN": "tt"}, qualidade, allow_fallback=False)


def test_sessao_confirmacao_parcial_preserva_negativa(tmp_path):
    pasta = str(tmp_path)
    auth.salvar_sessao(
        auth.Sessao(arl="a", metodo="arl", can_stream_hq=False, can_stream_lossless=None),
        pasta,
    )
    relida = auth.ler_sessao(pasta)
    assert relida.can_stream_hq is False
    assert relida.can_stream_lossless is None
