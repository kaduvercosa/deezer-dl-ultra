"""Login viável no iOS/a-Shell + capa buscada uma vez por álbum.

a-Shell: sem Playwright/cookie/página local (localhost/F12
inviáveis); ``dzdl login`` abre deezer.com/login via ``openurl``,
instruções curtas, ARL colado só oculto, validado antes de gravar
0600. Desktop mantém as rotas viáveis marcadas como desktop.
Capa: álbum uma busca, playlist agrupa por álbum (mesmo sem
album_id), avulsa só a dela, Apple primeiro e Deezer fallback
único -- contando as buscas.
"""

from __future__ import annotations

import os
import stat
import threading
import time

import pytest

from deezer_dl.api.models import Faixa
from deezer_dl.cli import login as login_mod
from deezer_dl.configuracao.settings import Settings
from deezer_dl.downloads import capa as capa_mod
from deezer_dl.nucleo.exceptions import AuthError


def _ashell(monkeypatch):
    monkeypatch.setattr(login_mod, "eh_ios_ashell", lambda: True)


def test_login_ashell_abre_deezer_e_cola_oculto_validando(tmp_path, monkeypatch, capsys):
    _ashell(monkeypatch)
    aberturas = []
    validados = []

    class ClienteFake:
        def validar_arl_completo(self, arl):
            validados.append(arl)
            return {"id": "7", "name": "Eduardo", "can_stream_hq": True}

    monkeypatch.setattr("deezer_dl.api.cliente.ClienteDeezer", lambda *a, **k: ClienteFake())
    guardou, _app = login_mod.executar_login(
        str(tmp_path),
        metodo="arl",
        oculto=lambda prompt: "arl-secreto-123",
        abrir_url=lambda: aberturas.append(login_mod.URL_LOGIN_DEEZER) or True,
    )
    saida = capsys.readouterr().out
    assert guardou
    assert aberturas == ["https://www.deezer.com/login"]
    assert validados == ["arl-secreto-123"]
    # Segredo nunca exibido; instruções curtas do a-Shell.
    assert "arl-secreto-123" not in saida
    assert "entrada oculta" in saida
    assert "Playwright" not in saida and "127.0.0.1" not in saida
    destino = tmp_path / "credentials.json"
    assert destino.is_file()
    if os.name == "posix":
        assert stat.S_IMODE(destino.stat().st_mode) == 0o600


def test_login_ashell_rotas_desktop_recusadas_conciso(monkeypatch):
    _ashell(monkeypatch)
    for metodo in ("browser", "from-browser", "web"):
        with pytest.raises(AuthError, match="não existe no iOS/a-Shell"):
            login_mod.executar_login(metodo=metodo, confirmar_troca=False)


def test_login_arl_com_espacos_nao_grava_nem_ecoa(tmp_path, monkeypatch):
    _ashell(monkeypatch)
    with pytest.raises(AuthError, match="ARL com espaços") as erro:
        login_mod.executar_login(
            str(tmp_path),
            metodo="arl",
            oculto=lambda prompt: "valor com espacos",
            abrir_url=lambda: True,
        )
    assert "valor com espacos" not in str(erro.value)
    assert not (tmp_path / "credentials.json").exists()


def test_instrucoes_desktop_marcam_rotas_desktop():
    texto = "\n".join(login_mod.instrucoes_oauth(False))
    assert "--browser       desktop" in texto
    assert "--web           desktop" in texto
    assert "a-Shell: abre o login" in texto


def _faixa(id_, album_id="", album="Álbum", artista="Artista", upc=""):
    return Faixa(id=id_, titulo=f"Faixa {id_}", artista=artista, album=album, album_id=album_id, upc=upc)


def test_capas_playlist_agrupa_album_e_avulsa_so_dela(monkeypatch):
    buscas = []

    def buscar_fake(settings, cliente, grupo, cancelar=None):
        buscas.append([f.id for f in grupo])
        return b"capa-" + grupo[0].id.encode(), None, "Apple Music HQ"

    monkeypatch.setattr(capa_mod, "buscar_capas_album", buscar_fake)
    faixas = [
        _faixa("1", album_id="10"),
        _faixa("2", album_id="10"),
        _faixa("3", album_id="10"),
        # Mesmo álbum sem album_id (playlist/gateway): agrupa.
        _faixa("4", album="Outro", artista="Banda"),
        _faixa("5", album="Outro", artista="Banda"),
        # Avulsa sem álbum: só a dela.
        _faixa("6", album=""),
    ]
    capas = capa_mod.capas_do_plano(Settings(), object(), faixas, trabalhadores=3)
    assert sorted(buscas) == [["1", "2", "3"], ["4", "5"], ["6"]]
    assert len(capas) == 3
    assert capas[capa_mod.chave_capa(faixas[0])][0] == b"capa-1"
    assert capas[capa_mod.chave_capa(faixas[3])][0] == b"capa-4"


def test_capa_apple_primeiro_deezer_fallback_unico(monkeypatch):
    downloads = []

    class Cliente:
        def baixar_capa(self, url):
            downloads.append(url)
            return b"bytes-deezer"

        def album_info(self, album_id):
            return None

    async def apple_sem_prova(*args, **kwargs):
        return "", "", "sem prova de identidade"

    monkeypatch.setattr("ultra_core.apple.capa.get_apple_hq_cover", apple_sem_prova)
    faixa = _faixa("1", album_id="10", upc="123")
    faixa.capa_url = "https://cdn.deezer.com/1000x1000.jpg"
    faixa.total_faixas_album = 10
    conteudo, origem = capa_mod.buscar_capa_album(Settings(), Cliente(), [faixa])
    assert conteudo == b"bytes-deezer"
    assert origem.startswith("Deezer (Apple:")
    # Fallback Deezer uma vez só (embutida=salva org: mesmo download).
    assert downloads == ["https://cdn.deezer.com/1000x1000.jpg"]


def test_buscar_uma_vez_paralelo_conta_uma_busca():
    cache: dict = {}
    travas: dict = {}
    trava_global = threading.Lock()
    chamadas = []

    def buscar():
        chamadas.append(1)
        time.sleep(0.05)
        return b"capa", "Apple Music HQ"

    resultados = []
    fios = [
        threading.Thread(
            target=lambda: resultados.append(
                capa_mod.buscar_uma_vez(cache, travas, trava_global, "album:10", buscar)
            )
        )
        for _ in range(6)
    ]
    for fio in fios:
        fio.start()
    for fio in fios:
        fio.join()
    assert chamadas == [1]
    assert resultados == [(b"capa", "Apple Music HQ")] * 6
