"""Capa salva e booklet antes do áudio, como no qobuz."""

import asyncio
import os

import pytest

from deezer_dl.api.models import Faixa
from deezer_dl.configuracao.settings import Settings
from deezer_dl.downloads import downloader as dl


def _plano(tmp_path, tipo="album"):
    faixa = Faixa(id="1", titulo="Um", artista="Art", album="Disco", album_id="a1", numero=1, total_faixas=1)
    plano = dl.PlanoLote(faixas=[faixa], pasta=str(tmp_path / "Disco"), tipo_destino=tipo)
    plano.destinos = {0: os.path.join(plano.pasta, "01. Um.flac")}
    plano.capas = {"a1": (b"\xff\xd8\xffcapa", "Apple")}
    return plano


def test_prepara_capa_e_booklet_e_corrige_qualidade(tmp_path):
    settings = Settings(directory=str(tmp_path), check_storage=False)
    plano = _plano(tmp_path)

    origem, booklet = dl.preparar_album(settings, plano)

    assert origem == "Apple" and booklet.endswith("Tracklist.txt")
    assert os.path.isfile(os.path.join(plano.pasta, "cover.jpg"))
    assert "QUALIDADE : pedida " in open(plano.booklet, encoding="utf-8").read()
    feito = dl.ResultadoItem(faixa=plano.faixas[0], qualidade_real="FLAC 16bit/44.1kHz")
    dl._corrigir_qualidade_booklet(plano, [feito])
    assert "QUALIDADE : FLAC 16bit/44.1kHz" in open(plano.booklet, encoding="utf-8").read()


def test_playlist_nao_prepara_e_album_existente_mostra_capa_booklet(tmp_path):
    settings = Settings(directory=str(tmp_path), check_storage=False)
    assert dl.preparar_album(settings, _plano(tmp_path, "playlist")) == ("", "")
    plano = _plano(tmp_path)
    os.makedirs(plano.pasta)
    open(plano.destinos[0], "wb").close()
    # Retomada/álbum existente: capa primeiro e booklet faltante,
    # igual ao qobuz -- nada de começar direto no Pulando/Baixando.
    origem, booklet = dl.preparar_album(settings, plano)
    assert origem == "Apple" and booklet.endswith("Tracklist.txt")
    # Segunda vez: capa igual anuncia origem, booklet existente não
    # é recriado nem reanunciado.
    assert dl.preparar_album(settings, plano) == ("Apple", "")


def test_fallback_deezer_nao_rebaixa_cover_existente(tmp_path):
    settings = Settings(directory=str(tmp_path), check_storage=False)
    plano = _plano(tmp_path)
    plano.capas = {"a1": (b"\xff\xd8\xffdeezer", "Deezer")}
    os.makedirs(plano.pasta)
    destino = os.path.join(plano.pasta, "cover.jpg")
    with open(destino, "wb") as fh:
        fh.write(b"\xff\xd8\xffapple-manual")
    origem, _booklet = dl.preparar_album(settings, plano)
    assert origem == ""
    assert open(destino, "rb").read() == b"\xff\xd8\xffapple-manual"


def test_baixar_plano_chama_o_preparo_antes_da_primeira_largada(tmp_path, monkeypatch):
    settings = Settings(directory=str(tmp_path), check_storage=False, lyrics=False)
    plano = _plano(tmp_path)
    ordem = []

    async def fake_baixar(settings_, cliente, faixa, pasta, **kwargs):
        if kwargs.get("inicio") is not None:
            kwargs["inicio"]()
        return dl.ResultadoItem(faixa=faixa, erro="sem rede")

    monkeypatch.setattr(dl, "baixar_faixa_async", fake_baixar)
    asyncio.run(
        dl.baixar_plano(
            settings,
            object(),
            plano,
            antes_do_audio=lambda: ordem.append("preparo"),
            inicio=lambda *a: ordem.append("largada"),
        )
    )
    assert ordem == ["preparo", "largada"]


def test_linha_viva_so_aparece_quando_parece_travado():
    from deezer_dl import cli

    viva = cli._LinhaVivaEtapas(1, sequencial=True, limiar_s=5.0)
    viva.registrar(1, "Um", "Capa", provedor="Apple", agora=100.0)
    assert viva.texto(agora=104.0, indice_atual=1) == ""
    assert "Capa" in viva.texto(agora=106.0, indice_atual=1)


def test_com_barra_o_audio_nao_tem_linha_viva():
    from deezer_dl import cli

    viva = cli._LinhaVivaEtapas(1, sequencial=True, limiar_s=0.0, ocultar_audio=True)
    viva.registrar(1, "Um", "Áudio", provedor="Deezer", motivo="HTTP 429", agora=100.0)
    assert viva.texto(agora=130.0, indice_atual=1) == ""
    viva.registrar(1, "Um", "Letra", agora=100.0)
    assert "Letra" in viva.texto(agora=101.0, indice_atual=1)


def test_audio_fica_visivel_se_a_barra_falhar():
    from deezer_dl import cli

    barra = cli._BarraSequencial(fabrica=lambda **_kw: (_ for _ in ()).throw(RuntimeError("sem tqdm")))
    barra.iniciar(0)
    viva = cli._LinhaVivaEtapas(1, sequencial=True, limiar_s=0.0)
    viva.ocultar_audio = barra.ativa
    viva.registrar(1, "Um", "Áudio", provedor="Deezer", motivo="HTTP 503", agora=100.0)
    assert "Áudio" in viva.texto(agora=101.0, indice_atual=1)


@pytest.mark.parametrize(
    ("originais", "traducoes", "alvo", "mantem"),
    [
        (
            ["eu não sei o que você quer de mim", "mas eu sei que é com você que eu vou"],
            ["i don't know what you want from me", "but i know that it is with you"],
            "pt",
            False,
        ),
        (
            ["eu não sei o que você quer de mim", "mas eu sei que é com você que eu vou"],
            ["i don't know what you want from me", "but i know that it is with you"],
            "en",
            True,
        ),
        (
            ["i don't know what you want from me", "but i know that it is with you"],
            ["eu não sei o que você quer de mim", "mas eu sei que é com você que eu vou"],
            "pt",
            True,
        ),
    ],
)
def test_traducao_da_deezer_so_quando_pedida(originais, traducoes, alvo, mantem):
    from deezer_dl.letras import servico

    pares = tuple((i * 1000, o, t) for i, (o, t) in enumerate(zip(originais, traducoes, strict=True)))
    texto = "\n".join(f"[00:0{i}.00]{v}" for i in (0, 1) for v in (originais[i], traducoes[i]))

    class Cliente:
        def buscar_letra_detalhada(self, faixa_id, *, idioma, prazo_s=None):
            return texto, True, True, pares

    saida, _sinc, bilingue, novos = servico._chamar_nativa(Cliente(), "1", idioma=alvo, prazo_s=None)
    assert bilingue is mantem
    assert (saida == texto) is mantem
    if not mantem:
        assert saida == f"[00:00.00]{originais[0]}\n[00:01.00]{originais[1]}"
        assert all(tr == "" for _ms, _o, tr in novos)


def test_viva_da_capa_colada_no_painel_pula_uma_linha(monkeypatch, capsys):
    from deezer_dl import cli

    monkeypatch.setattr(cli, "_terminal_vivo", lambda **kw: True)
    monkeypatch.setattr(cli, "_TRANSITORIA_LINHAS", 0)
    viva = cli._LinhaVivaEtapas(1, limiar_s=0.0, respiro_capa=True)
    viva.registrar(1, "Um", "Capa", provedor="Apple", agora=100.0)
    cli._marcar_separador()  # painel fechou: respiro entre blocos
    viva.desenhar(agora=101.0)
    # Um branco depois do painel e a viva; Capa salva nasce nela.
    # Windows traduz o \n do separador p/ \r\n no stderr real.
    err = capsys.readouterr().err.replace("\r\n", "\n")
    assert err.startswith("\n\r\033[K[-] Capa: Apple")
    assert cli._TRANSITORIA_LINHAS == 1  # só a viva, sem branco próprio
    assert cli._TRANSITORIA_SEPARADA is True
    viva.apagar()
    assert capsys.readouterr().err.count("\033[K") == 1

    outra = cli._LinhaVivaEtapas(1, limiar_s=0.0, respiro_capa=True)
    outra.registrar(1, "Um", "Letra", agora=100.0)
    assert not outra.texto(agora=101.0).startswith("\n")


def _flac_minimo(bits, taxa):
    """FLAC mínimo com STREAMINFO válido p/ a sonda de qualidade."""
    streaminfo = bytearray(34)
    streaminfo[0:2] = (4096).to_bytes(2, "big")
    streaminfo[2:4] = (4096).to_bytes(2, "big")
    valor = (taxa << 44) | (1 << 41) | ((bits - 1) << 36) | taxa
    streaminfo[10:18] = valor.to_bytes(8, "big")
    return b"fLaC" + bytes([0x80]) + len(streaminfo).to_bytes(3, "big") + bytes(streaminfo)


def test_booklet_provisorio_sobrevive_a_cancelar_e_retomar(tmp_path):
    """Devin PR #49: provisório de cancelamento é finalizado na retomada."""
    settings = Settings(directory=str(tmp_path), check_storage=False)
    plano = _plano(tmp_path)
    _origem, booklet = dl.preparar_album(settings, plano)
    assert booklet and "QUALIDADE : pedida " in open(plano.booklet, encoding="utf-8").read()

    # Cancelou antes da primeira faixa e retomou: plano novo, mesmo
    # destino. O provisório não é recriado nem reanunciado, mas é
    # adotado p/ o fecho registrar a qualidade entregue.
    retomado = _plano(tmp_path)
    _origem2, booklet2 = dl.preparar_album(settings, retomado)
    assert booklet2 == "" and retomado.booklet == plano.booklet
    feito = dl.ResultadoItem(faixa=retomado.faixas[0], qualidade_real="FLAC 16bit/44,1kHz")
    dl._corrigir_qualidade_booklet(retomado, [feito])
    texto = open(retomado.booklet, encoding="utf-8").read()
    assert "QUALIDADE : FLAC 16bit/44,1kHz" in texto and "pedida" not in texto


def test_booklet_do_usuario_sem_marca_nao_e_adotado(tmp_path):
    settings = Settings(directory=str(tmp_path), check_storage=False)
    plano = _plano(tmp_path)
    os.makedirs(plano.pasta)
    manual = os.path.join(plano.pasta, "Disco - Tracklist.txt")
    with open(manual, "w", encoding="utf-8") as fh:
        fh.write("QUALIDADE : anotação minha\n")
    dl.preparar_album(settings, plano)
    assert plano.booklet == ""
    feito = dl.ResultadoItem(faixa=plano.faixas[0], qualidade_real="FLAC 16bit/44,1kHz")
    dl._corrigir_qualidade_booklet(plano, [feito])
    assert open(manual, encoding="utf-8").read() == "QUALIDADE : anotação minha\n"


def test_booklet_hires_corrigido_antes_de_renomear_pasta(tmp_path):
    """Devin PR #49: rename Hi-Res não deixa a qualidade pedida no final."""
    settings = Settings(directory=str(tmp_path), quality=3, check_storage=False)
    faixa = Faixa(
        id="1", titulo="Um", artista="Art", album="Disco", album_id="a1", numero=1, total_faixas=1, ano=2026
    )
    plano = dl.PlanoLote(faixas=[faixa], pasta=dl.pasta_album(settings, faixa), tipo_destino="album")
    plano.destinos = {0: os.path.join(plano.pasta, "01. Um.flac")}
    plano.capas = {"a1": (b"\xff\xd8\xffcapa", "Apple")}
    dl.preparar_album(settings, plano)
    assert "QUALIDADE : pedida " in open(plano.booklet, encoding="utf-8").read()

    # Pediu Hi-Res, entregou CD: pasta ganha a etiqueta real e o
    # Tracklist movido junto já nasce corrigido nela.
    with open(plano.destinos[0], "wb") as fh:
        fh.write(_flac_minimo(16, 44100))
    resultado = dl.ResultadoItem(faixa=faixa, caminho=plano.destinos[0], qualidade_real="FLAC 16bit/44,1kHz")
    dl._pasta_qualidade_real(settings, plano, [resultado])
    assert os.path.basename(plano.pasta).endswith("[FLAC 16／44.1]")
    assert os.path.dirname(plano.booklet) == plano.pasta
    texto = open(plano.booklet, encoding="utf-8").read()
    assert "QUALIDADE : FLAC 16bit/44,1kHz" in texto and "pedida" not in texto


def test_delay_longo_nao_avisa_antes_de_5s(monkeypatch):
    """Devin PR #49: --delay 40 não mostra espera no início da pausa."""
    import ultra_core.demora as demora

    from deezer_dl import cli

    chamadas = {}

    class FakePaths:
        @staticmethod
        def eh_ios():
            return True

    monkeypatch.setattr(cli, "paths_mod", FakePaths)
    monkeypatch.setattr(demora, "configurar_demora", lambda **kw: chamadas.update(kw))
    cli._configurar_demora_da_cli(["dl", "x", "--delay", "40"])
    assert chamadas["limiar_viva"] == 5.0
    assert chamadas["limiar_conhecida"] == float("inf")

    # Configuração real do vigia com relógio simulado: pausa
    # conhecida de 40 s só aparece depois de 5 s decorridos.
    agora = [1000.0]
    escritos = []
    vigia = demora.VigiaDemora(
        demora.ConfigDemora(
            tty=True,
            cor=False,
            largura=80,
            escrever=escritos.append,
            relogio=lambda: agora[0],
            limiar_viva=chamadas["limiar_viva"],
            limiar_conhecida=chamadas["limiar_conhecida"],
            limiar_permanente=chamadas["limiar_permanente"],
        )
    )
    vigia.iniciar("pausa entre faixas", servico="Deezer", motivo="pausa", espera_conhecida=40.0)
    assert escritos == []
    agora[0] += 4.0
    vigia.tick()
    assert escritos == []
    agora[0] += 2.0
    vigia.tick()
    # 1ª aparição do vigia: núcleo novo prefixa o branco, o
    # publicado (0.10.8/0.10.9) não -- o escritor aceita os dois.
    assert escritos and escritos[-1].startswith(("\n\r", "\r"))
    assert "Aguardando: Deezer" in escritos[-1]


def test_provisorio_de_faixa_avulsa_nao_encolhe_album_inteiro(tmp_path):
    """Devin PR #51: provisório menor é regenerado pelo álbum completo."""
    settings = Settings(directory=str(tmp_path), check_storage=False)
    avulsa = _plano(tmp_path)
    dl.preparar_album(settings, avulsa)
    assert "[01] Um" in open(avulsa.booklet, encoding="utf-8").read()

    faixas = [
        Faixa(id="1", titulo="Um", artista="Art", album="Disco", album_id="a1", numero=1, total_faixas=2),
        Faixa(id="2", titulo="Dois", artista="Art", album="Disco", album_id="a1", numero=2, total_faixas=2),
    ]
    album = dl.PlanoLote(faixas=faixas, pasta=avulsa.pasta, tipo_destino="album")
    album.destinos = {
        0: os.path.join(album.pasta, "01. Um.flac"),
        1: os.path.join(album.pasta, "02. Dois.flac"),
    }
    _origem, booklet = dl.preparar_album(settings, album)
    assert booklet.endswith("Tracklist.txt")
    texto = open(album.booklet, encoding="utf-8").read()
    assert "[01] Um" in texto and "[02] Dois" in texto and "QUALIDADE : pedida " in texto


def test_correcao_do_booklet_e_atomica_e_nao_regrava_corrigido(tmp_path, monkeypatch):
    """Devin PR #51: falha de escrita não trunca o Tracklist existente."""
    settings = Settings(directory=str(tmp_path), check_storage=False)
    plano = _plano(tmp_path)
    dl.preparar_album(settings, plano)
    original = open(plano.booklet, encoding="utf-8").read()

    import ultra_core.auxiliares.arquivos as arquivos

    def falhar(*a, **k):
        raise OSError("disco cheio")

    monkeypatch.setattr(arquivos, "atomic_writer", falhar)
    feito = dl.ResultadoItem(faixa=plano.faixas[0], qualidade_real="FLAC 16bit/44,1kHz")
    dl._corrigir_qualidade_booklet(plano, [feito])
    assert open(plano.booklet, encoding="utf-8").read() == original

    monkeypatch.undo()
    dl._corrigir_qualidade_booklet(plano, [feito])
    corrigido = open(plano.booklet, encoding="utf-8").read()
    assert "QUALIDADE : FLAC 16bit/44,1kHz" in corrigido
    # Já corrigido: segunda chamada não regrava (mtime intacto).
    mtime = os.stat(plano.booklet).st_mtime_ns
    dl._corrigir_qualidade_booklet(plano, [feito])
    assert os.stat(plano.booklet).st_mtime_ns == mtime


def test_no_credits_nao_apaga_provisorio_de_escopo_menor(tmp_path):
    """Devin PR #51: --no-credits não descarta o Tracklist existente."""
    settings = Settings(directory=str(tmp_path), check_storage=False)
    avulsa = _plano(tmp_path)
    dl.preparar_album(settings, avulsa)
    faixas = [
        Faixa(id="1", titulo="Um", artista="Art", album="Disco", album_id="a1", numero=1, total_faixas=2),
        Faixa(id="2", titulo="Dois", artista="Art", album="Disco", album_id="a1", numero=2, total_faixas=2),
    ]
    album = dl.PlanoLote(faixas=faixas, pasta=avulsa.pasta, tipo_destino="album")
    album.destinos = {
        0: os.path.join(album.pasta, "01. Um.flac"),
        1: os.path.join(album.pasta, "02. Dois.flac"),
    }
    sem_creditos = Settings(directory=str(tmp_path), check_storage=False, no_credits=True)
    dl.preparar_album(sem_creditos, album)
    assert os.path.isfile(avulsa.booklet)
    resultados = [
        dl.ResultadoItem(faixa=f, caminho=album.destinos[i], qualidade_real="FLAC 16bit/44,1kHz")
        for i, f in enumerate(faixas)
    ]
    dl.gravar_capa_e_sentinela(sem_creditos, album, resultados, None, sentinela=False)
    assert os.path.isfile(avulsa.booklet)
    # Marca preservada: parcial não vira definitivo sem créditos.
    assert "QUALIDADE : pedida " in open(avulsa.booklet, encoding="utf-8").read()
    # Com créditos, o completo substitui o parcial e finaliza.
    dl.gravar_capa_e_sentinela(settings, album, resultados, None, sentinela=False)
    texto = open(avulsa.booklet, encoding="utf-8").read()
    assert "[01] Um" in texto and "[02] Dois" in texto
    assert "QUALIDADE : FLAC 16bit/44,1kHz" in texto and "pedida" not in texto


def test_cover_apple_atomico_e_fecho_substitui_antiga(tmp_path, monkeypatch):
    """Devin PR #57: falha preserva original; Apple tardia substitui."""
    settings = Settings(directory=str(tmp_path), check_storage=False)
    plano = _plano(tmp_path)
    os.makedirs(plano.pasta)
    destino = os.path.join(plano.pasta, "cover.jpg")
    with open(destino, "wb") as fh:
        fh.write(b"original")
    # Fecho com Apple tardia substitui a capa Deezer antiga.
    resultado = dl.ResultadoItem(faixa=plano.faixas[0], caminho=plano.destinos[0])
    dl.gravar_capa_e_sentinela(settings, plano, [resultado], b"apple-nova", sentinela=False)
    assert open(destino, "rb").read() == b"apple-nova"
    # Fallback Deezer no fecho não rebaixa.
    plano.capas = {"a1": (b"deezer", "Deezer")}
    dl.gravar_capa_e_sentinela(settings, plano, [resultado], b"deezer", sentinela=False)
    assert open(destino, "rb").read() == b"apple-nova"


def test_preparo_avulsa_hires_na_variante_etiquetada(tmp_path):
    """Devin PR #57: sem pasta sem etiqueta duplicada."""
    settings = Settings(directory=str(tmp_path), quality=3, check_storage=False)
    plano = _plano(tmp_path)
    variante = str(tmp_path / "Disco [FLAC 24／96]")
    os.makedirs(variante)
    plano.destinos = {0: os.path.join(variante, "01. Um.flac")}
    open(plano.destinos[0], "wb").close()
    origem, booklet = dl.preparar_album(settings, plano)
    assert plano.pasta == variante
    assert origem == "Apple" and booklet.endswith("Tracklist.txt")
    assert os.path.isfile(os.path.join(variante, "cover.jpg"))
    assert not os.path.exists(str(tmp_path / "Disco"))


def test_playlist_sync_nao_sobrescreve_cover_personalizado(tmp_path):
    """Devin PR #57: capa Apple de faixa nova não troca capa da playlist."""
    settings = Settings(directory=str(tmp_path), check_storage=False)
    plano = _plano(tmp_path, "playlist")
    os.makedirs(plano.pasta)
    destino = os.path.join(plano.pasta, "cover.jpg")
    with open(destino, "wb") as fh:
        fh.write(b"personalizada")
    resultado = dl.ResultadoItem(faixa=plano.faixas[0], caminho=plano.destinos[0])
    dl.gravar_capa_e_sentinela(settings, plano, [resultado], b"apple-album", sentinela=False)
    assert open(destino, "rb").read() == b"personalizada"


def test_tracklist_album_filtrado_lista_catalogo_completo(tmp_path):
    """Devin PR #68: blacklist filtra 1 de 2; Tracklist lista as 2.

    Depois, álbum inteiro sem filtro na mesma pasta: o Tracklist
    continua listando as 2 (não nasce incompleto nem encolhe).
    """
    settings = Settings(directory=str(tmp_path), check_storage=False)
    catalogo = [
        Faixa(id="1", titulo="Um", artista="Art", album="Disco", album_id="a1", numero=1, total_faixas=2),
        Faixa(id="2", titulo="Dois", artista="Art", album="Disco", album_id="a1", numero=2, total_faixas=2),
    ]
    pasta = str(tmp_path / "Disco")
    # 1ª execução: blacklist deixou só a faixa 1 no plano; a lista
    # completa do catálogo vai só p/ os créditos.
    filtrado = dl.planejar_album(settings, None, [catalogo[0]], completo=False, faixas_catalogo=catalogo)
    filtrado.pasta = pasta
    filtrado.destinos = {0: os.path.join(pasta, "01. Um.flac")}
    _origem, booklet = dl.preparar_album(settings, filtrado)
    assert booklet.endswith("Tracklist.txt")
    texto = open(filtrado.booklet, encoding="utf-8").read()
    assert "[01] Um" in texto and "[02] Dois" in texto
    feito = dl.ResultadoItem(
        faixa=catalogo[0], caminho=filtrado.destinos[0], qualidade_real="FLAC 16bit/44,1kHz"
    )
    dl.gravar_capa_e_sentinela(settings, filtrado, [feito], None, sentinela=False)
    texto = open(filtrado.booklet, encoding="utf-8").read()
    assert "[01] Um" in texto and "[02] Dois" in texto
    assert "QUALIDADE : FLAC 16bit/44,1kHz" in texto

    # 2ª execução: álbum inteiro, sem filtro, mesma pasta.
    inteiro = dl.planejar_album(settings, None, catalogo, faixas_catalogo=catalogo)
    inteiro.pasta = pasta
    inteiro.destinos = {
        0: os.path.join(pasta, "01. Um.flac"),
        1: os.path.join(pasta, "02. Dois.flac"),
    }
    dl.preparar_album(settings, inteiro)
    resultados = [
        dl.ResultadoItem(faixa=f, caminho=inteiro.destinos[i], qualidade_real="FLAC 16bit/44,1kHz")
        for i, f in enumerate(catalogo)
    ]
    dl.gravar_capa_e_sentinela(settings, inteiro, resultados, None, sentinela=False)
    texto = open(filtrado.booklet, encoding="utf-8").read()
    assert "[01] Um" in texto and "[02] Dois" in texto
