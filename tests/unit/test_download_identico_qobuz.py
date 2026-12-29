"""Design de download idêntico ao qobuz em todos os casos.

Sequencial: ``[01/03] Baixando:`` em accent, barra tqdm, ramos ao
vivo ``├─ Áudio transferido``/``Procurando letras``/``Letras``/
``Qualidade`` e um único ``└─ Concluído: Título``. Paralelo: bloco
atômico na ordem de conclusão com Arquivo (métricas)/Origem/Letras/
Qualidade, sem Capa, sem linha agregada, rótulos caindo no estreito.
Existente é ``Pulando: arquivo (Já existe · qualidade)``; falha é
``Não concluída``/``Erro:``; resumo é o ``RESUMO DO ÁLBUM`` do
núcleo, sem ``[+]``. Atalho/JSON/quiet não vazam desenho de terminal.
"""

from __future__ import annotations

import argparse
import os
import re

from deezer_dl import cli
from deezer_dl.api.models import Faixa
from deezer_dl.configuracao.settings import Settings
from deezer_dl.downloads.downloader import PlanoLote, ResultadoItem
from deezer_dl.downloads.transferencia import ProgressoTransferencia

_ANSI = re.compile(r"\x1b\[[0-9;]*m")


def _prog(baixados, total=100, estado="baixando"):
    return ProgressoTransferencia(
        baixados=baixados,
        total=total,
        velocidade_bps=1024,
        eta_s=5,
        tentativa=1,
        total_tentativas=4,
        estado=estado,
        motivo="",
    )


def _faixas(total=3):
    return [
        Faixa(
            id=str(i),
            titulo=f"Faixa {nome}",
            artista="Artista",
            album="Disco",
            album_id="a1",
            numero=i,
            total_faixas=total,
        )
        for i, nome in enumerate(["Um", "Dois", "Três"][:total], start=1)
    ]


def _executar(tmp_path, monkeypatch, *, workers=1, largura=100, args_extra=None, settings_extra=None):
    faixas = _faixas()
    settings = Settings(
        directory=str(tmp_path),
        max_workers=workers,
        lyrics=True,
        check_storage=False,
        **(settings_extra or {}),
    )
    plano = PlanoLote(faixas=faixas, pasta=str(tmp_path))
    monkeypatch.setenv("COLUMNS", str(largura))
    monkeypatch.setenv("NO_COLOR", "1")
    cli._bloco_emitido = False

    async def baixar_fake(settings_, cliente, plano_, **kw):
        resultados = []
        for indice, faixa in enumerate(plano_.faixas):
            kw["inicio"](indice, faixa)
        ordem = [0, 1, 2] if workers == 1 else [2, 0, 1]
        for indice in ordem:
            faixa = plano_.faixas[indice]
            kw["progresso_download"](indice, faixa, _prog(50))
            kw["progresso_download"](indice, faixa, _prog(100, estado="concluido"))
            if indice == 1:
                resultado = ResultadoItem(
                    faixa=faixa,
                    caminho=os.path.join(str(tmp_path), "02. Faixa Dois.flac"),
                    pulada=True,
                    qualidade_real="FLAC 16bit/44.1kHz",
                    posicao_lote=2,
                )
            elif indice == 2:
                resultado = ResultadoItem(faixa=faixa, erro="HTTP 404 no stream", posicao_lote=3)
            else:
                kw["etapa"](indice, faixa, "letra:inicio")
                kw["etapa"](indice, faixa, "letra: LRCLIB|sincronizada")
                resultado = ResultadoItem(
                    faixa=faixa,
                    caminho=os.path.join(str(tmp_path), "01. Faixa Um.flac"),
                    qualidade_real="FLAC 24bit/192kHz",
                    letra_origem="LRCLIB · sincronizada · PT · lrc/embutida",
                    capa_origem="Apple",
                    tamanho_bytes=44_800_000,
                    tempo_download_s=7.3,
                    posicao_lote=1,
                )
            kw["progresso"](resultado)
            kw["concluido"](resultado)
            resultados.append(resultado)
        return sorted(resultados, key=lambda r: r.posicao_lote)

    monkeypatch.setattr(cli, "baixar_plano", baixar_fake)
    monkeypatch.setattr(cli, "gravar_capa_e_sentinela", lambda *a, **kw: None)
    monkeypatch.setattr(cli, "_eventos_e_hooks", lambda *a, **kw: None)
    monkeypatch.setattr(cli, "_terminal_vivo", lambda **kw: False)
    valores = {"dry_run": False, "atalho": False, "no_sentinel": True, "no_m3u": True}
    valores.update(args_extra or {})
    args = argparse.Namespace(**valores)
    codigo = cli._executar_plano(
        args, settings, object(), plano, titulo="Álbum", subtitulo="Artista -- Disco"
    )
    return codigo


def test_sequencial_ramos_ao_vivo_e_um_so_fecho(tmp_path, monkeypatch, capsys):
    assert _executar(tmp_path, monkeypatch, workers=1) == 1
    saida = _ANSI.sub("", capsys.readouterr().out)
    linhas = [linha for linha in saida.splitlines() if "Faixa Um" in linha]
    assert linhas[0].startswith("[01/03] Baixando: Faixa Um")
    # Sem nota de reuso da capa na largada, idêntico ao qobuz.
    assert "capa uma vez por álbum" not in saida
    assert "reutilizada nas faixas" not in saida
    for ramo in (
        "[01/03] ├─ Áudio transferido",
        "[01/03] ├─ Letras:",
        "[01/03] ├─ Qualidade",
        "[01/03] └─ Concluído: Faixa Um",
    ):
        assert ramo in saida, ramo
    assert saida.count("└─ Concluído: Faixa Um") == 1
    assert "Procurando letras" not in saida  # só a linha "Letras:"
    assert "sincronizadas · via LRCLIB" in saida and "só no metadata" not in saida
    assert "Buscando letra" not in saida and "├─ Capa" not in saida
    # Existente e falha no desenho do qobuz.
    assert "[02/03] Pulando: 02. Faixa Dois.flac (Já existe · FLAC 16bit/44.1kHz)" in saida
    assert "[03/03] Erro: HTTP 404 no stream" in saida
    # Resumo do núcleo, qualidade mista agrupada, sem [+].
    assert "RESUMO DO ÁLBUM" in saida and "Baixadas" in saida and "1/3" in saida
    assert "Já existentes" in saida and "Falhas" in saida
    # Agregado misto agrupado com contagens (quebra na caixa de 72).
    assert "Qualidade entregue: FLAC 24bit/192kHz · 1 faixa · FLAC 16bit/44,1kHz · 1 faixa" in " ".join(
        saida.replace("│", " ").split()
    )
    assert "[+]" not in saida


def test_paralelo_bloco_atomico_ordem_de_conclusao(tmp_path, monkeypatch, capsys):
    assert _executar(tmp_path, monkeypatch, workers=3) == 1
    saida = _ANSI.sub("", capsys.readouterr().out)
    # Conclusão fora de ordem: o bloco sai na ordem em que concluiu.
    assert saida.index("Não concluída: Faixa Três") < saida.index("Concluído: Faixa Um")
    assert saida.index("Concluído: Faixa Um") < saida.index("Pulando: 02. Faixa Dois")
    bloco = saida[saida.index("[01/03] └─ Concluído: Faixa Um") :]
    for ramo in ("├─ Arquivo", "├─ Origem", "├─ Letras", "└─ Qualidade"):
        assert ramo in bloco, ramo
    assert "42,7 MB · 7,3 s · 5,9 MB/s" in bloco  # métricas, sem nome do arquivo
    assert "01. Faixa Um.flac" not in bloco
    assert "via LRCLIB" in bloco and "Capa" not in bloco
    assert "Procurando letras" not in saida  # suprimido no paralelo (qobuz)
    assert "Aguardando:" not in saida


def test_paralelo_estreito_rotulos_caem(tmp_path, monkeypatch, capsys):
    _executar(tmp_path, monkeypatch, workers=3, largura=40)
    saida = _ANSI.sub("", capsys.readouterr().out)
    bloco = saida[saida.index("Concluído: Faixa Um") : saida.index("RESUMO")]
    assert "Arquivo" not in bloco and "Qualidade" not in bloco
    assert "42,7 MB" in bloco and "FLAC 24bit/192kHz" in bloco
    assert all(len(linha) <= 40 for linha in saida.splitlines())


def test_quiet_so_existente_e_erro(tmp_path, monkeypatch, capsys):
    _executar(tmp_path, monkeypatch, workers=1, args_extra={"quiet": True})
    captura = capsys.readouterr()
    saida = _ANSI.sub("", captura.out + captura.err)
    assert "Baixando:" not in saida and "Concluído:" not in saida
    assert "RESUMO" not in saida
    assert "Pulando: 02. Faixa Dois.flac" in saida
    assert "Erro: HTTP 404" in saida


def test_json_sem_desenho_humano(tmp_path, monkeypatch, capsys):
    _executar(tmp_path, monkeypatch, workers=3, settings_extra={"progress_json": True})
    saida = capsys.readouterr().out
    assert "Baixando:" not in saida and "Concluído:" not in saida
    assert "RESUMO" not in saida and '"evento": "faixa_concluida"' in saida
    # Existente/falha também só como evento: JSONL puro (devin PR #34).
    assert "Pulando:" not in saida and "Não concluída" not in saida
    import json as _json

    for linha in saida.splitlines():
        if linha.strip():
            _json.loads(linha)


def test_dry_run_simulando_e_pulando(tmp_path, monkeypatch, capsys):
    _executar(tmp_path, monkeypatch, workers=1, args_extra={"dry_run": True})
    saida = _ANSI.sub("", capsys.readouterr().out)
    assert "Simulando: Faixa Um" in saida
    assert "RESUMO DO ÁLBUM" in saida


def test_painel_inicial_header_qobuz(tmp_path, monkeypatch, capsys):
    from deezer_dl.api.models import Album
    from deezer_dl.api.referencia import Referencia
    from deezer_dl.cli import _emitir_painel_conteudo

    monkeypatch.setenv("NO_COLOR", "1")
    cli._bloco_emitido = False
    album = Album(
        id="a1",
        titulo="Disco",
        artista="Artista",
        faixas=_faixas(),
        total_faixas=3,
        ano=2024,
    )

    class Cliente:
        def album(self, album_id):
            return album

    settings = Settings(directory=str(tmp_path), check_storage=False)
    args = argparse.Namespace(atalho=False, quiet=False)
    monkeypatch.setattr(cli, "_buscar_catalogo", lambda args_, cliente, tipo, item_id: album)
    _emitir_painel_conteudo(args, settings, Cliente(), Referencia(tipo="album", id="a1"))
    saida = _ANSI.sub("", capsys.readouterr().out)
    assert "╭─ ÁLBUM" in saida
    assert "TÍTULO" in saida and "QUALIDADE PEDIDA" in saida
    assert "MODO" in saida and "DESTINO" in saida
    assert saida.index("MODO") < saida.index("DESTINO")
    assert "CAPA" not in saida and "LETRA" not in saida
    # Caixa de 48 do header do núcleo, igual ao qobuz.
    assert all(len(linha) <= 48 for linha in saida.splitlines() if linha.strip())


def test_no_progress_so_tira_barra_igual_qobuz(tmp_path, monkeypatch, capsys):
    _executar(tmp_path, monkeypatch, workers=1, settings_extra={"progress_bar": False})
    saida = _ANSI.sub("", capsys.readouterr().out)
    assert "Baixando: Faixa Um" in saida  # largada fica, igual ao qobuz
    assert "Concluído: Faixa Um" in saida and "RESUMO DO ÁLBUM" in saida


def test_id_pelado_resolve_tipo_sem_emitir_painel(tmp_path, monkeypatch, capsys):
    # tag-only/quiet/JSON/Atalho não emitem painel, mas o ID pelado
    # precisa do tipo resolvido para a rota funcionar (devin PR #34).
    from deezer_dl.api.models import Album
    from deezer_dl.api.referencia import Referencia
    from deezer_dl.cli import _emitir_painel_conteudo

    album = Album(id="a1", titulo="Disco", artista="Artista", faixas=_faixas(), total_faixas=3)

    def buscar(args_, cliente, tipo, item_id):
        if tipo != "album":
            raise cli.DeezerUltraError("não é deste tipo")
        return album

    monkeypatch.setattr(cli, "_buscar_catalogo", buscar)
    settings = Settings(directory=str(tmp_path), check_storage=False)
    for extra in ({"tag_only": True}, {"quiet": True}, {"atalho": True}):
        args = argparse.Namespace(**extra)
        ref = _emitir_painel_conteudo(args, settings, object(), Referencia(tipo="", id="a1"))
        assert ref.tipo == "album", extra
    assert capsys.readouterr().out == ""


def test_albums_only_recusa_id_pelado_de_faixa(tmp_path, monkeypatch):
    # ID pelado resolve p/ faixa depois da 1ª validação: revalidar
    # mesmo sem painel (quiet/JSON/Atalho) -- devin PR #34.
    import pytest

    from deezer_dl.api.referencia import Referencia

    faixa = _faixas(1)[0]
    monkeypatch.setattr(cli, "_buscar_catalogo", lambda args_, cliente, tipo, item_id: faixa)
    settings = Settings(directory=str(tmp_path), check_storage=False, albums_only=True)
    args = argparse.Namespace(quiet=True)
    with pytest.raises(cli.DeezerUltraError, match="albums_only"):
        cli._baixar_ref(args, settings, object(), Referencia(tipo="", id="1"))
