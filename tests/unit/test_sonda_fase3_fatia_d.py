"""Sonda fase 3, fatia D: monolíngue sincronizada sobe p/ bilíngue.

Sem ``--force``, existente sincronizado sem tradução (origem de
provedor registrada) busca upgrade e só aceita candidata bilíngue
de nível estritamente melhor na prioridade do Eduardo (Deezer
traduzido > externo traduzido > Deezer sincronizada > outros
sincronizada > Google). Sem bilíngue melhor, a existente fica
intacta como preservada -- nunca incompleto eterno/retry. Manual
sem origem e config sem idioma alvo não buscam. ``dl --force``
nunca rebaixa bilíngue antiga. Offline, sem rede.
"""

from __future__ import annotations

import argparse
import asyncio
import importlib

import httpx
from ultra_core.letras.engine import LyricsCandidate

from deezer_dl import cli
from deezer_dl.api.models import Faixa
from deezer_dl.biblioteca.local import letra_embutida
from deezer_dl.configuracao.settings import Settings
from deezer_dl.downloads import downloader
from deezer_dl.downloads.downloader import PlanoLote, baixar_faixa, baixar_plano
from deezer_dl.letras import servico
from deezer_dl.tags import escrita
from tests.unit.test_modos import MP3

DEEZER_BILINGUE = (
    "[00:01.00]Hello deezer\n[00:01.00]Olá deezer\n[00:03.00]World deezer\n[00:03.00]Mundo deezer"
)
LRCRED_BILINGUE = (
    "[00:01.00]Hello lrcred\n[00:01.00]Olá lrcred\n[00:03.00]World lrcred\n[00:03.00]Mundo lrcred"
)
MONO = "[00:01.00]Hello mono\n[00:03.00]World mono"
MONO_OUTRA = "[00:01.00]Hello outra\n[00:03.00]World outra"


def _faixa() -> Faixa:
    return Faixa(
        id="42",
        titulo="Música",
        artista="Artista",
        album="Álbum",
        album_id="9",
        numero=3,
        total_faixas=16,
        total_faixas_album=16,
        ano=2026,
        data="2026-01-02",
        genero="Pop",
        generos=["Pop"],
        explicita=True,
        isrc="BRXXX2600001",
        upc="123456789012",
    )


def _arquivo(tmp_path, *, letra=MONO, origem="LrcRed · sincronizada · EN · lrc/embutida"):
    caminho = str(tmp_path / "03. Música.mp3")
    with open(caminho, "wb") as fh:
        fh.write(MP3)
    escrita.gravar(
        caminho,
        _faixa(),
        qualidade_real="MP3 128kbps",
        letra=letra,
        letra_origem=origem,
    )
    return caminho


def _candidata(texto, fonte, *, bilingue=False, tipo=""):
    return LyricsCandidate(
        texto,
        fonte,
        True,
        language="en+pt" if bilingue else "en",
        bilingual=bilingue,
        translation_kind=tipo,
    )


class _ClienteNativo:
    tem_arl = True
    ultimos_headers_stream: dict = {}

    def __init__(self, texto=MONO_OUTRA, bilingue=False):
        self.texto = texto
        self.bilingue = bilingue
        self.consultas = 0

    def buscar_letra_detalhada(self, faixa_id, **kwargs):
        self.consultas += 1
        return self.texto, True, self.bilingue, ()

    def buscar_letra(self, faixa_id):
        self.consultas += 1
        return self.texto, True


def _motor(real, settings, provedores):
    motor = real.MotorLetras(settings=real.opcoes(settings), session=httpx.Client())
    for nome, candidata in provedores.items():
        setattr(motor, f"_provider_{nome}", lambda query, c=candidata: c)
    return motor


def test_mono_existente_sobe_para_deezer_bilingue_sem_force(tmp_path):
    real = importlib.reload(servico)
    settings = Settings(lyrics_providers="deezer,lrcred")
    motor = _motor(real, settings, {"lrcred": _candidata(MONO_OUTRA, "LrcRed")})
    caminho = _arquivo(tmp_path)
    resultado = real.completar_letra(
        settings,
        _faixa(),
        caminho,
        cliente=_ClienteNativo(DEEZER_BILINGUE, True),
        engine=motor,
        force=False,
    )
    assert resultado["success"] and resultado["alterada"]
    assert resultado["source"] == "Deezer" and resultado["bilingual"]
    assert letra_embutida(caminho) == DEEZER_BILINGUE
    assert "tradução humana" in resultado["origem_mesclada"]


def test_mono_deezer_sobe_para_externo_bilingue_sem_force(tmp_path):
    real = importlib.reload(servico)
    settings = Settings(lyrics_providers="deezer,lrcred")
    motor = _motor(
        real,
        settings,
        {"lrcred": _candidata(LRCRED_BILINGUE, "LrcRed", bilingue=True, tipo="humana")},
    )
    caminho = _arquivo(tmp_path, origem="Deezer · sincronizada · EN · lrc/embutida")
    resultado = real.completar_letra(
        settings,
        _faixa(),
        caminho,
        cliente=_ClienteNativo(MONO_OUTRA, False),
        engine=motor,
        force=False,
    )
    assert resultado["success"] and resultado["alterada"]
    assert resultado["source"] == "LrcRed" and resultado["bilingual"]
    assert letra_embutida(caminho) == LRCRED_BILINGUE


def test_sem_bilingue_melhor_preserva_mono_sem_loop(tmp_path):
    real = importlib.reload(servico)
    settings = Settings(lyrics_providers="deezer,lrcred")
    # Deezer mono (nível 5) é "melhor" que LrcRed mono (6), mas sem
    # tradução não é upgrade: nada troca só p/ churn de provedor.
    motor = _motor(real, settings, {"lrcred": _candidata(MONO_OUTRA, "LrcRed")})
    caminho = _arquivo(tmp_path)
    antes = open(caminho, "rb").read()
    resultado = real.completar_letra(
        settings,
        _faixa(),
        caminho,
        cliente=_ClienteNativo(MONO_OUTRA, False),
        engine=motor,
        force=False,
    )
    assert resultado["success"] and resultado["ja_completa"]
    assert not resultado["alterada"]
    assert resultado.get("upgrade_bilingue") is True
    assert letra_embutida(caminho) == MONO
    assert open(caminho, "rb").read() == antes


def test_manual_sem_origem_e_sem_idioma_nao_buscum_upgrade(tmp_path):
    real = importlib.reload(servico)
    settings = Settings(lyrics_providers="deezer,lrcred")
    motor = _motor(
        real,
        settings,
        {"lrcred": _candidata(LRCRED_BILINGUE, "LrcRed", bilingue=True, tipo="humana")},
    )
    cliente = _ClienteNativo(DEEZER_BILINGUE, True)
    caminho = _arquivo(tmp_path, origem="")
    resultado = real.completar_letra(settings, _faixa(), caminho, cliente=cliente, engine=motor, force=False)
    assert resultado["ja_completa"] and not resultado["alterada"]
    assert cliente.consultas == 0
    assert letra_embutida(caminho) == MONO

    sem_idioma = Settings(
        lyrics_providers="deezer,lrcred",
        lyrics_translation_lang="",
        lyrics_auto_translation=False,
    )
    caminho2 = _arquivo(tmp_path)
    resultado2 = real.completar_letra(
        sem_idioma, _faixa(), caminho2, cliente=cliente, engine=motor, force=False
    )
    assert resultado2["ja_completa"] and not resultado2["alterada"]
    assert cliente.consultas == 0
    assert letra_embutida(caminho2) == MONO


def test_existente_sem_bilingue_e_preservado_nao_incompleto(tmp_path):
    real = importlib.reload(servico)
    settings = Settings(
        directory=str(tmp_path),
        quality=0,
        max_workers=1,
        check_storage=False,
        embed_art=False,
        save_cover_file=False,
        lyrics_providers="deezer,lrcred",
    )
    motor = _motor(real, settings, {"lrcred": _candidata(MONO_OUTRA, "LrcRed")})
    caminho = _arquivo(tmp_path)
    resultado, motivo = downloader._completar_existente(
        settings,
        _ClienteNativo(MONO_OUTRA, False),
        _faixa(),
        caminho,
        capa=None,
        capa_origem="",
        capa_pendente=None,
        apple_faixa="",
        apple_album="",
        etapa=None,
        engine=motor,
    )
    assert resultado is not None, motivo
    assert resultado.estado == "existente preservado", resultado.detalhe_estado
    assert "sem tradução mantida" in resultado.detalhe_estado
    assert letra_embutida(caminho) == MONO


def test_existente_com_bilingue_e_completado(tmp_path):
    real = importlib.reload(servico)
    settings = Settings(
        directory=str(tmp_path),
        quality=0,
        max_workers=1,
        check_storage=False,
        embed_art=False,
        save_cover_file=False,
        lyrics_providers="deezer,lrcred",
    )
    motor = _motor(real, settings, {"lrcred": _candidata(MONO_OUTRA, "LrcRed")})
    caminho = _arquivo(tmp_path)
    resultado, motivo = downloader._completar_existente(
        settings,
        _ClienteNativo(DEEZER_BILINGUE, True),
        _faixa(),
        caminho,
        capa=None,
        capa_origem="",
        capa_pendente=None,
        apple_faixa="",
        apple_album="",
        etapa=None,
        engine=motor,
    )
    assert resultado is not None, motivo
    assert resultado.estado == "existente completado", resultado.detalhe_estado
    assert letra_embutida(caminho) == DEEZER_BILINGUE
    assert "BILINGUAL" in resultado.letra_origem or "tradução" in resultado.letra_origem


def test_prefetch_busca_upgrade_e_nao_busca_bilingue_pronta(tmp_path, monkeypatch):
    real = importlib.reload(servico)
    buscas = []

    def criar_motor_fake(settings, cliente=None):
        return object(), None

    async def prebuscar_fake(settings, faixa, **kw):
        buscas.append(faixa.id)
        if kw.get("terminou") is not None:
            kw["terminou"].set()
        return {"tipo": "entrega", "faixa": faixa.id}

    monkeypatch.setattr(real, "criar_motor", criar_motor_fake)
    monkeypatch.setattr(real, "prebuscar_letra_async", prebuscar_fake)
    monkeypatch.setattr(real, "fechar_motor", lambda motor, sessao=None: None)
    monkeypatch.setattr(
        downloader,
        "_completar_letra",
        lambda *a, **kw: "LrcRed · sincronizada · lrc/embutida",
    )

    async def baixar_faixa_fake(settings, cliente, faixa, pasta, **kw):
        from deezer_dl.downloads.downloader import ResultadoItem

        # Existente real espera a captura ao completar a letra;
        # aqui só dá tempo da pré-busca largar junto do áudio.
        await asyncio.sleep(0.1)
        return ResultadoItem(faixa=faixa, caminho=kw["destino_reservado"], pulada=True)

    monkeypatch.setattr(downloader, "baixar_faixa_async", baixar_faixa_fake)

    class ClienteFake:
        tem_arl = False

    faixa = _faixa()
    caminho = _arquivo(tmp_path)
    settings = Settings(directory=str(tmp_path), max_workers=1, lyrics=True)
    plano = PlanoLote(faixas=[faixa], pasta=str(tmp_path), destinos={0: caminho})
    resultados = asyncio.run(baixar_plano(settings, ClienteFake(), plano))
    assert all(not r.erro for r in resultados)
    assert buscas == [faixa.id]

    buscas.clear()
    caminho_bilingue = _arquivo(
        tmp_path,
        letra=DEEZER_BILINGUE,
        origem="Deezer · sincronizada · EN+PT · tradução humana no mesmo campo "
        "LYRICS, timestamps iguais · lrc/embutida",
    )
    plano2 = PlanoLote(faixas=[faixa], pasta=str(tmp_path), destinos={0: caminho_bilingue})
    resultados2 = asyncio.run(baixar_plano(settings, ClienteFake(), plano2))
    assert all(not r.erro for r in resultados2)
    assert buscas == []


def test_lyrics_dry_run_anuncia_upgrade_e_force(tmp_path):
    caminho = _arquivo(tmp_path)
    estado, motivo = cli._processar_letra_arquivo(
        argparse.Namespace(), Settings(), caminho, force=False, dry_run=True
    )
    assert estado == "dry-run"
    assert "bilíngue" in motivo
    estado_forcado, motivo_forcado = cli._processar_letra_arquivo(
        argparse.Namespace(), Settings(), caminho, force=True, dry_run=True
    )
    assert estado_forcado == "dry-run"
    assert "--force" in motivo_forcado


def test_dl_force_nao_rebaixa_bilingue_antiga(tmp_path, monkeypatch):
    real = importlib.reload(servico)
    settings = Settings(
        directory=str(tmp_path),
        quality=0,
        max_workers=1,
        check_storage=False,
        embed_art=False,
        save_cover_file=False,
        lyrics_providers="deezer,lrcred",
    )
    caminho = _arquivo(
        tmp_path,
        letra=DEEZER_BILINGUE,
        origem="Deezer · sincronizada · EN+PT · tradução humana no mesmo campo "
        "LYRICS, timestamps iguais · lrc/embutida",
    )
    motor = _motor(real, settings, {"lrcred": _candidata(MONO_OUTRA, "LrcRed")})

    class Cliente(_ClienteNativo):
        def baixar_stream_completo(self, faixa, *, qualidade, allow_fallback):
            return MP3, "MP3", ".mp3", "MP3 128kbps"

    resultado = baixar_faixa(
        settings,
        Cliente(MONO_OUTRA, False),
        _faixa(),
        str(tmp_path),
        destino_reservado=caminho,
        forcar=True,
        motor_letra=motor,
    )
    assert not resultado.erro
    assert letra_embutida(caminho) == DEEZER_BILINGUE
    assert "tradução humana" in resultado.letra_origem


def test_dl_force_async_nao_rebaixa_bilingue_antiga(tmp_path):
    real = importlib.reload(servico)
    settings = Settings(
        directory=str(tmp_path),
        quality=0,
        max_workers=1,
        check_storage=False,
        embed_art=False,
        save_cover_file=False,
        lyrics_providers="deezer,lrcred",
    )
    caminho = _arquivo(
        tmp_path,
        letra=DEEZER_BILINGUE,
        origem="Deezer · sincronizada · EN+PT · tradução humana no mesmo campo "
        "LYRICS, timestamps iguais · lrc/embutida",
    )
    motor = _motor(real, settings, {"lrcred": _candidata(MONO_OUTRA, "LrcRed")})

    class Cliente(_ClienteNativo):
        def baixar_stream_completo(self, faixa, *, qualidade, allow_fallback):
            return MP3, "MP3", ".mp3", "MP3 128kbps"

    resultado = asyncio.run(
        downloader.baixar_faixa_async(
            settings,
            Cliente(MONO_OUTRA, False),
            _faixa(),
            str(tmp_path),
            destino_reservado=caminho,
            forcar=True,
            motor_letra=motor,
        )
    )
    assert not resultado.erro
    assert letra_embutida(caminho) == DEEZER_BILINGUE
    assert "tradução humana" in resultado.letra_origem


def test_dl_force_preserva_letra_bilingue_local_em_downloads_repetidos(tmp_path):
    real = importlib.reload(servico)
    settings = Settings(
        directory=str(tmp_path),
        quality=0,
        max_workers=1,
        check_storage=False,
        embed_art=False,
        save_cover_file=False,
        lyrics_providers="deezer,lrcred",
    )
    origem_manual = "local · tradução humana no mesmo campo LYRICS, timestamps iguais · lrc/embutida"
    caminho = _arquivo(tmp_path, letra=DEEZER_BILINGUE, origem=origem_manual)
    motor = _motor(real, settings, {"lrcred": _candidata(MONO_OUTRA, "LrcRed")})

    class Cliente(_ClienteNativo):
        def baixar_stream_completo(self, faixa, *, qualidade, allow_fallback):
            return MP3, "MP3", ".mp3", "MP3 128kbps"

    cliente = Cliente(MONO_OUTRA, False)
    for _ in range(2):
        resultado = baixar_faixa(
            settings,
            cliente,
            _faixa(),
            str(tmp_path),
            destino_reservado=caminho,
            forcar=True,
            motor_letra=motor,
        )
        assert not resultado.erro
        assert letra_embutida(caminho) == DEEZER_BILINGUE
        assert "tradução humana" in resultado.letra_origem
        assert "Deezer" not in resultado.letra_origem


def test_matriz_parcial_so_mono_sobe_bilingue_fica(tmp_path):
    real = importlib.reload(servico)
    settings = Settings(
        lyrics_providers="deezer,lrcred",
        lyrics_format="ambos",
        lyrics_location="embutida",
    )
    motor = _motor(
        real,
        settings,
        {"lrcred": _candidata(LRCRED_BILINGUE, "LrcRed", bilingue=True, tipo="humana")},
    )
    caminho = _arquivo(
        tmp_path,
        origem="LrcRed · sincronizada · EN · lrc/embutida; "
        "Deezer · sincronizada · EN+PT · tradução humana no mesmo campo "
        "LYRICS, timestamps iguais · ttml/embutida",
    )
    # TTML embutido bilíngue já presente; só o LRC mono é alvo.
    escrita.gravar_valores(
        caminho,
        {
            "LYRICS_TTML": [
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<tt xmlns="http://www.w3.org/ns/ttml" xml:lang="en+pt"><body><div>'
                '<p begin="00:00:01.000" end="00:00:03.000">Hello deezer<br/>Olá deezer</p>'
                "</div></body></tt>"
            ]
        },
    )
    resultado = real.completar_letra(
        settings,
        _faixa(),
        caminho,
        cliente=_ClienteNativo(MONO_OUTRA, False),
        engine=motor,
        force=False,
    )
    assert resultado["success"] and resultado["alterada"]
    assert letra_embutida(caminho) == LRCRED_BILINGUE
    assert not resultado["upgrade_sem_melhor"]


def _arquivo_duas_saidas(tmp_path):
    """Embutida Deezer bilíngue (nível 1) + .lrc mono (nível 6)."""
    caminho = _arquivo(
        tmp_path,
        letra=DEEZER_BILINGUE,
        origem="Deezer · sincronizada · EN+PT · tradução humana no mesmo campo "
        "LYRICS, timestamps iguais · lrc/embutida; "
        "LrcRed · sincronizada · EN · lrc/arquivo",
    )
    with open(str(tmp_path / "03. Música.lrc"), "w", encoding="utf-8") as fh:
        fh.write(MONO)
    return caminho


def _settings_ambos(tmp_path):
    return Settings(
        directory=str(tmp_path),
        quality=0,
        max_workers=1,
        check_storage=False,
        embed_art=False,
        save_cover_file=False,
        lyrics_providers="deezer,lrcred",
        lyrics_location="ambos",
    )


def test_dl_force_restaura_so_saida_rebaixada(tmp_path):
    # Devin PR #62: preservar a embutida bilíngue antiga não pode
    # devolver o .lrc novo traduzido ao estado monolíngue.
    real = importlib.reload(servico)
    settings = _settings_ambos(tmp_path)
    caminho = _arquivo_duas_saidas(tmp_path)
    motor = _motor(
        real,
        settings,
        {"lrcred": _candidata(LRCRED_BILINGUE, "LrcRed", bilingue=True, tipo="humana")},
    )

    class Cliente(_ClienteNativo):
        def baixar_stream_completo(self, faixa, *, qualidade, allow_fallback):
            return MP3, "MP3", ".mp3", "MP3 128kbps"

    resultado = baixar_faixa(
        settings,
        Cliente(MONO_OUTRA, False),
        _faixa(),
        str(tmp_path),
        destino_reservado=caminho,
        forcar=True,
        motor_letra=motor,
    )
    assert not resultado.erro
    assert letra_embutida(caminho) == DEEZER_BILINGUE
    sidecar = open(str(tmp_path / "03. Música.lrc"), encoding="utf-8").read()
    assert "Olá lrcred" in sidecar and "Hello mono" not in sidecar
    assert "Deezer" in resultado.letra_origem and "lrc/embutida" in resultado.letra_origem
    assert "LrcRed" in resultado.letra_origem and "lrc/arquivo" in resultado.letra_origem


def test_dl_force_async_restaura_so_saida_rebaixada(tmp_path):
    real = importlib.reload(servico)
    settings = _settings_ambos(tmp_path)
    caminho = _arquivo_duas_saidas(tmp_path)
    motor = _motor(
        real,
        settings,
        {"lrcred": _candidata(LRCRED_BILINGUE, "LrcRed", bilingue=True, tipo="humana")},
    )

    class Cliente(_ClienteNativo):
        def baixar_stream_completo(self, faixa, *, qualidade, allow_fallback):
            return MP3, "MP3", ".mp3", "MP3 128kbps"

    resultado = asyncio.run(
        downloader.baixar_faixa_async(
            settings,
            Cliente(MONO_OUTRA, False),
            _faixa(),
            str(tmp_path),
            destino_reservado=caminho,
            forcar=True,
            motor_letra=motor,
        )
    )
    assert not resultado.erro
    assert letra_embutida(caminho) == DEEZER_BILINGUE
    sidecar = open(str(tmp_path / "03. Música.lrc"), encoding="utf-8").read()
    assert "Olá lrcred" in sidecar and "Hello mono" not in sidecar
    assert "Deezer" in resultado.letra_origem and "lrc/embutida" in resultado.letra_origem
    assert "LrcRed" in resultado.letra_origem and "lrc/arquivo" in resultado.letra_origem


def test_upgrade_nao_bloqueado_por_saida_sem_sincronia(tmp_path):
    # Devin PR #62: only_synced desligado, embutida plana não pode
    # bloquear o upgrade bilíngue do .lrc sincronizado monolíngue.
    real = importlib.reload(servico)
    settings = Settings(
        directory=str(tmp_path),
        quality=0,
        max_workers=1,
        check_storage=False,
        embed_art=False,
        save_cover_file=False,
        lyrics_providers="deezer,lrcred",
        lyrics_location="ambos",
        only_synced_lyrics=False,
    )
    caminho = _arquivo(
        tmp_path,
        letra="Hello plain\nWorld plain",
        origem="Manual · sem sincronização · lrc/embutida; LrcRed · sincronizada · EN · lrc/arquivo",
    )
    with open(str(tmp_path / "03. Música.lrc"), "w", encoding="utf-8") as fh:
        fh.write(MONO)
    motor = _motor(
        real,
        settings,
        {"lrcred": _candidata(LRCRED_BILINGUE, "LrcRed", bilingue=True, tipo="humana")},
    )
    resultado, motivo = downloader._completar_existente(
        settings,
        _ClienteNativo(MONO_OUTRA, False),
        _faixa(),
        caminho,
        capa=None,
        capa_origem="",
        capa_pendente=None,
        apple_faixa="",
        apple_album="",
        etapa=None,
        engine=motor,
    )
    assert resultado is not None, motivo
    sidecar = open(str(tmp_path / "03. Música.lrc"), encoding="utf-8").read()
    assert "Olá lrcred" in sidecar and "Hello mono" not in sidecar
    assert letra_embutida(caminho) == "Hello plain\nWorld plain"


def test_dl_force_so_arquivo_preserva_embutida(tmp_path):
    # Devin PR #62: buscar só o .lrc não apaga a embutida antiga.
    real = importlib.reload(servico)
    settings = Settings(
        directory=str(tmp_path),
        quality=0,
        max_workers=1,
        check_storage=False,
        embed_art=False,
        save_cover_file=False,
        lyrics_providers="lrcred",
        lyrics_location="arquivo",
    )
    caminho = _arquivo(
        tmp_path,
        letra=DEEZER_BILINGUE,
        origem="Deezer · sincronizada · EN+PT · tradução humana no mesmo campo "
        "LYRICS, timestamps iguais · lrc/embutida; "
        "Deezer · sincronizada · EN+PT · tradução humana · lrc/arquivo",
    )
    with open(str(tmp_path / "03. Música.lrc"), "w", encoding="utf-8") as fh:
        fh.write(DEEZER_BILINGUE)
    motor = _motor(real, settings, {"lrcred": _candidata(MONO_OUTRA, "LrcRed")})

    class Cliente(_ClienteNativo):
        def baixar_stream_completo(self, faixa, *, qualidade, allow_fallback):
            return MP3, "MP3", ".mp3", "MP3 128kbps"

    resultado = baixar_faixa(
        settings,
        Cliente(MONO_OUTRA, False),
        _faixa(),
        str(tmp_path),
        destino_reservado=caminho,
        forcar=True,
        motor_letra=motor,
    )
    assert not resultado.erro
    assert letra_embutida(caminho) == DEEZER_BILINGUE
    sidecar = open(str(tmp_path / "03. Música.lrc"), encoding="utf-8").read()
    assert sidecar == DEEZER_BILINGUE  # .lrc antigo restaurado, sem rebaixar
    assert "lrc/embutida" in resultado.letra_origem
