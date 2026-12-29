"""Limpeza automática da lixeira do iOS/a-Shell (contrato dos irmãos).

Só iOS, candidatos fechados validados sem symlink, retenção 7d,
teto 1024MB, graça de 1h (mtime+ctime), throttle 24h com bypass de
espaço baixo/força, env ULTRA_TRASH_AUTO_CLEAN, dry-run nunca apaga
e gatilhos dl/fila/retry/doctor/cleanup sem linha solta nas
superfícies silenciosas. Tudo em casa temporária, sem tocar em
lixeira real.
"""

from __future__ import annotations

import os
import time

import pytest

from deezer_dl.biblioteca import lixeira
from deezer_dl.configuracao.settings import ConfigError, Settings

AGORA = 1_800_000_000.0
DIA = 86400.0


def _casa(tmp_path):
    casa = tmp_path / "casa"
    (casa / "Documents" / ".Trash").mkdir(parents=True)
    return casa


def _entrada(casa, nome, *, idade_dias, tamanho=10, ctime_idade_horas=None):
    caminho = casa / "Documents" / ".Trash" / nome
    caminho.write_bytes(b"x" * tamanho)
    mtime = AGORA - idade_dias * DIA
    os.utime(caminho, (mtime, mtime))
    return caminho


def _limpar(casa, **kw):
    kw.setdefault("casa", str(casa))
    kw.setdefault("sistema", "ios")
    kw.setdefault("agora", AGORA)
    kw.setdefault("env", {})
    kw.setdefault("espaco_livre", 100 * 1024**3)
    return lixeira.limpar_lixeira_automatica(**kw)


def test_fora_do_ios_e_noop(tmp_path):
    casa = _casa(tmp_path)
    velho = _entrada(casa, "velho.bin", idade_dias=30)
    resultado = _limpar(casa, sistema="linux")
    assert not resultado.executou and resultado.motivo == "fora do iOS/a-Shell"
    assert velho.exists()


def test_retencao_apaga_velho_e_mantem_novo(tmp_path):
    casa = _casa(tmp_path)
    velho = _entrada(casa, "velho.bin", idade_dias=8, tamanho=100)
    novo = _entrada(casa, "novo.bin", idade_dias=1, tamanho=50)
    resultado = _limpar(casa)
    assert resultado.executou and resultado.itens_removidos == 1
    assert resultado.bytes_liberados == 100 and resultado.bytes_restantes == 50
    assert not velho.exists() and novo.exists()
    assert (casa / "Documents" / ".Trash").is_dir()  # pasta nunca sai


def test_graca_ctime_recem_movido_nao_sai(tmp_path):
    casa = _casa(tmp_path)
    # mtime antigo, mas acabou de ser movido p/ lixeira (ctime agora):
    # graça de 1h protege mesmo vencida a retenção.
    caminho = casa / "Documents" / ".Trash" / "recem.bin"
    caminho.write_bytes(b"x" * 10)
    os.utime(caminho, (AGORA - 30 * DIA, AGORA - 30 * DIA))
    resultado = _limpar(casa, agora=time.time())
    assert caminho.exists() and resultado.itens_removidos == 0


def test_teto_apaga_mais_antigas_ate_caber(tmp_path):
    casa = _casa(tmp_path)
    _entrada(casa, "a.bin", idade_dias=3, tamanho=400_000)
    _entrada(casa, "b.bin", idade_dias=2, tamanho=400_000)
    recente = _entrada(casa, "c.bin", idade_dias=0.1, tamanho=400_000)
    resultado = _limpar(casa, retention_days=365, max_size_mb=1)
    assert resultado.itens_removidos == 1  # só a mais antiga
    assert recente.exists() and resultado.bytes_restantes == 800_000


def test_dry_run_nunca_apaga_nem_marca(tmp_path):
    casa = _casa(tmp_path)
    velho = _entrada(casa, "velho.bin", idade_dias=30, tamanho=42)
    resultado = _limpar(casa, dry_run=True)
    assert resultado.simulado and resultado.bytes_liberados == 42
    assert velho.exists()
    assert not (casa / "Documents" / ".ultra-dl" / ".trash-auto-clean").exists()


def test_throttle_24h_e_bypass_espaco_e_forca(tmp_path):
    casa = _casa(tmp_path)
    _entrada(casa, "velho.bin", idade_dias=30)
    assert _limpar(casa).itens_removidos == 1
    _entrada(casa, "velho2.bin", idade_dias=30)
    segurado = _limpar(casa, agora=AGORA + 3600)
    assert not segurado.executou and "24h" in segurado.motivo
    baixo = _limpar(casa, agora=AGORA + 3600, espaco_livre=1024)
    assert baixo.executou and baixo.motivo == "espaço livre baixo"
    _entrada(casa, "velho3.bin", idade_dias=30)
    forcado = _limpar(casa, agora=AGORA + 3700, forcar=True)
    assert forcado.executou and forcado.motivo == "forçada"


def test_desligada_e_env_vencem_forca(tmp_path):
    casa = _casa(tmp_path)
    velho = _entrada(casa, "velho.bin", idade_dias=30)
    resultado = _limpar(casa, habilitado=False, forcar=True)
    assert not resultado.executou and "desligada" in resultado.motivo and velho.exists()
    resultado = _limpar(casa, env={"ULTRA_TRASH_AUTO_CLEAN": "0"}, forcar=True)
    assert not resultado.executou and velho.exists()
    # Env 1 liga mesmo com config desligada; dry-run desligada simula.
    simulado = _limpar(casa, habilitado=False, dry_run=True)
    assert simulado.bytes_liberados == 10 and velho.exists()
    ligado = _limpar(casa, habilitado=False, env={"ULTRA_TRASH_AUTO_CLEAN": "1"})
    assert ligado.executou and not velho.exists()


@pytest.mark.skipif(os.name == "nt", reason="symlink sem privilégio no Windows do CI")
def test_symlink_candidato_e_interno(tmp_path):
    casa = _casa(tmp_path)
    alvo = tmp_path / "fora"
    alvo.mkdir()
    (alvo / "segredo.bin").write_bytes(b"s" * 10)
    # Symlink dentro da lixeira: apaga só o link, alvo intacto.
    link = casa / "Documents" / ".Trash" / "link.bin"
    link.symlink_to(alvo / "segredo.bin")
    os.utime(link, (AGORA - 30 * DIA, AGORA - 30 * DIA), follow_symlinks=False)
    resultado = _limpar(casa)
    assert not link.exists() and (alvo / "segredo.bin").exists()
    assert resultado.itens_removidos == 1
    # ~/.Trash symlink p/ fora: candidato recusado inteiro.
    (casa / ".Trash").symlink_to(alvo)
    resultado = _limpar(casa, forcar=True)
    assert str(casa / ".Trash") not in resultado.pastas
    assert (alvo / "segredo.bin").exists()


@pytest.mark.skipif(os.name == "nt", reason="symlink sem privilégio no Windows do CI")
def test_documents_symlink_recusa(tmp_path):
    casa = tmp_path / "casa"
    casa.mkdir()
    real = tmp_path / "docs-real"
    (real / ".Trash").mkdir(parents=True)
    (real / ".Trash" / "velho.bin").write_bytes(b"x" * 10)
    os.utime(real / ".Trash" / "velho.bin", (AGORA - 30 * DIA, AGORA - 30 * DIA))
    (casa / "Documents").symlink_to(real)
    resultado = _limpar(casa)
    assert resultado.pastas == [] and (real / ".Trash" / "velho.bin").exists()


@pytest.mark.skipif(os.name == "nt", reason="symlink sem privilégio no Windows do CI")
def test_marcador_symlink_nao_segue(tmp_path):
    casa = _casa(tmp_path)
    _entrada(casa, "velho.bin", idade_dias=30)
    pasta_marcador = casa / "Documents" / ".ultra-dl"
    pasta_marcador.mkdir()
    alvo = tmp_path / "alvo-marcador"
    alvo.write_text("original")
    (pasta_marcador / ".trash-auto-clean").symlink_to(alvo)
    resultado = _limpar(casa)
    assert resultado.executou and alvo.read_text() == "original"


def test_erro_por_entrada_nao_derruba(tmp_path, monkeypatch):
    casa = _casa(tmp_path)
    _entrada(casa, "a.bin", idade_dias=30)
    _entrada(casa, "b.bin", idade_dias=30)
    apagar_real = lixeira._apagar
    chamadas = {"n": 0}

    def apagar_falho(entrada, agora=None):
        chamadas["n"] += 1
        if chamadas["n"] == 1:
            raise OSError("sem permissão")
        return apagar_real(entrada, agora)

    monkeypatch.setattr(lixeira, "_apagar", apagar_falho)
    resultado = _limpar(casa)
    assert resultado.itens_removidos == 1 and len(resultado.erros) == 1


def test_inspecionar_so_mede(tmp_path):
    casa = _casa(tmp_path)
    _entrada(casa, "velho.bin", idade_dias=30, tamanho=33)
    resultado = lixeira.inspecionar_lixeira(casa=str(casa), sistema="ios", env={})
    assert resultado.bytes_restantes == 33 and resultado.itens_restantes == 1
    assert (casa / "Documents" / ".Trash" / "velho.bin").exists()
    fora = lixeira.inspecionar_lixeira(casa=str(casa), sistema="linux", env={})
    assert fora.motivo == "fora do iOS/a-Shell"
    assert lixeira.detalhe_doctor(fora, Settings()) == "só no iOS/a-Shell; aqui nada é varrido"
    assert lixeira.detalhe_curto(fora) == "só no iOS/a-Shell"


def test_config_padrao_e_validacao():
    settings = Settings()
    assert settings.trash_auto_clean is True
    assert settings.trash_retention_days == 7 and settings.trash_max_size_mb == 1024
    settings.validate()
    with pytest.raises(ConfigError):
        Settings(trash_retention_days=366).validate()
    with pytest.raises(ConfigError):
        Settings(trash_max_size_mb=-1).validate()


def test_executar_linha_e_silencioso(tmp_path):
    casa = _casa(tmp_path)
    _entrada(casa, "velho.bin", idade_dias=30, tamanho=2048)
    linhas: list[str] = []
    resultado = lixeira.executar(
        Settings(), emitir=linhas.append, casa=str(casa), sistema="ios", agora=AGORA, env={}
    )
    assert resultado.bytes_liberados == 2048
    assert linhas and linhas[-1].startswith("Lixeira: liberou 2 KiB")
    _entrada(casa, "velho2.bin", idade_dias=30, tamanho=2048)
    linhas.clear()
    lixeira.executar(
        Settings(),
        forcar=True,
        mostrar_linha=False,
        emitir=linhas.append,
        casa=str(casa),
        sistema="ios",
        agora=AGORA,
        env={},
    )
    assert linhas == []  # silencioso limpa sem linha solta


def test_limpeza_nao_delega_exclusao_ao_nucleo(monkeypatch, tmp_path):
    casa = _casa(tmp_path)
    primeiro = _entrada(casa, "primeiro.bin", idade_dias=30)
    segundo = _entrada(casa, "segundo.bin", idade_dias=29)

    class MotorFake:
        @staticmethod
        def limpar_lixeira_automatica(**kw):
            raise AssertionError("exclusão do núcleo não tem limite/identidade seguros")

        @staticmethod
        def inspecionar_lixeira(**kw):
            return None

    monkeypatch.setattr(lixeira, "motor_do_nucleo", lambda: MotorFake)
    resultado = lixeira._limpar(
        Settings(),
        forcar=True,
        dry_run=False,
        aviso=None,
        casa=str(casa),
        sistema="ios",
        agora=AGORA,
        env={},
        limite_itens=1,
    )
    assert resultado.itens_removidos == 1 and resultado.itens_restantes == 1
    assert sum(caminho.exists() for caminho in (primeiro, segundo)) == 1


def test_gatilhos_dl_fila_retry_e_silencioso(monkeypatch):
    import argparse

    from deezer_dl import cli

    chamadas = []
    gatilho_real = cli._gatilho_lixeira
    monkeypatch.setattr(cli, "_gatilho_lixeira", lambda args, **kw: chamadas.append(args.comando))
    monkeypatch.setattr(cli, "_cmd_dl", lambda args: 0)
    monkeypatch.setattr(cli, "_cmd_retry", lambda args: 0)
    monkeypatch.setattr(cli, "_cmd_fila", lambda args: 0)
    assert cli.main(["dl", "https://www.deezer.com/track/1"]) == 0
    assert cli.main(["retry"]) == 0
    assert cli.main(["fila", "baixar"]) == 0
    assert cli.main(["fila", "retry"]) == 0
    assert chamadas == ["dl", "retry", "fila", "fila"]
    chamadas.clear()
    assert cli.main(["fila", "listar"]) == 0
    assert chamadas == []  # listar não varre

    # Superfície silenciosa: quiet/JSON/Atalho sem linha solta.
    capturado = {}

    def executar_fake(settings, **kw):
        capturado.update(kw)
        return lixeira.ResultadoLimpezaLixeira()

    monkeypatch.setattr(lixeira, "executar", executar_fake)
    monkeypatch.setattr(cli, "_settings", lambda args: Settings(progress_json=True))
    gatilho_real(argparse.Namespace(json=True, atalho=False, quiet=False))
    assert capturado["mostrar_linha"] is False


def test_doctor_item_e_json_trash(tmp_path, monkeypatch, capsys):
    import argparse
    import json

    from deezer_dl import cli

    resultado = lixeira.ResultadoLimpezaLixeira(motivo="fora do iOS/a-Shell", simulado=True)
    monkeypatch.setattr(cli, "_gatilho_lixeira", lambda args, **kw: resultado)
    monkeypatch.setattr(cli, "_settings", lambda args: Settings(directory=str(tmp_path)))
    args = argparse.Namespace(
        perfil="", dry_run=True, json=True, fix=False, force=False, canario_qualidade=None
    )
    assert cli._cmd_doctor(args) == 0
    dados = json.loads(capsys.readouterr().out)
    assert dados["trash"]["motivo"] == "fora do iOS/a-Shell"
    item = [i for i in dados["itens"] if i["nome"] == "Lixeira"]
    assert item and item[0]["nivel"] == "ok"  # fora do iOS: informativo


def test_cleanup_json_trash_e_force_nao_apaga(tmp_path, monkeypatch, capsys):
    import json

    from deezer_dl import cli

    capturado = {}

    def gatilho_fake(args, **kw):
        capturado.update(kw)
        return lixeira.ResultadoLimpezaLixeira(
            motivo="automática", simulado=kw["dry_run"], bytes_liberados=1024, itens_removidos=1
        )

    monkeypatch.setattr(cli, "_gatilho_lixeira", gatilho_fake)
    monkeypatch.setenv("DEEZER_DL_ULTRA_CONFIG_DIR", str(tmp_path / "cfg"))
    assert cli.main(["cleanup", str(tmp_path), "--force", "--json"]) == 0
    dados = json.loads(capsys.readouterr().out)
    assert dados["trash"]["bytes_liberados"] == 1024
    assert capturado == {"forcar": False, "dry_run": True, "limite_itens": None}  # --force simula
    assert cli.main(["cleanup", str(tmp_path), "--apagar", "--json"]) == 0
    capsys.readouterr()
    assert capturado == {"forcar": True, "dry_run": False, "limite_itens": None}


def test_config_invalida_nao_reativa_limpeza(monkeypatch):
    import argparse

    from deezer_dl import cli

    def settings_quebrado(args):
        raise ValueError("chave inválida")

    monkeypatch.setattr(cli, "_settings", settings_quebrado)
    resultado = cli._gatilho_lixeira(argparse.Namespace(dry_run=False, simular=False))
    assert not resultado.executou and "configuração inválida" in resultado.motivo


def test_limite_itens_e_troca_na_varredura(tmp_path):
    casa = _casa(tmp_path)
    _entrada(casa, "a.bin", idade_dias=30)
    _entrada(casa, "b.bin", idade_dias=29)
    resultado = _limpar(casa, limite_itens=1)
    assert resultado.itens_removidos == 1 and resultado.itens_restantes == 1
    # Arquivo trocado depois da seleção: graça de novo, não apaga.
    caminho = casa / "Documents" / ".Trash" / "b.bin"
    entrada = lixeira._Entrada(str(caminho), AGORA - 29 * DIA, 10, ctime=AGORA - 29 * DIA, inode=999999)
    assert lixeira._apagar(entrada, AGORA) is False and caminho.exists()


def test_arquivo_trocado_apos_selecao_nao_e_apagado(tmp_path, monkeypatch):
    casa = _casa(tmp_path)
    caminho = _entrada(casa, "troca.bin", idade_dias=30)
    apagar_real = lixeira._apagar
    lstat_real = os.lstat
    estado = {"entrada": None, "trocado": False}

    def lstat_com_identidade_nova(path):
        info = lstat_real(path)
        entrada = estado["entrada"]
        if estado["trocado"] and os.fspath(path) == entrada.caminho:
            # Simula uma troca com identidade diferente em todos os SOs;
            # Windows não garante que ctime/inode reflitam os.replace igual Unix.
            from types import SimpleNamespace

            return SimpleNamespace(st_ctime=entrada.ctime + 1, st_ino=info.st_ino)
        return info

    def trocar_antes_de_apagar(entrada, agora=None):
        estado["entrada"] = entrada
        substituto = caminho.with_name("substituto.bin")
        substituto.write_bytes(b"novo e recente")
        os.replace(substituto, caminho)
        estado["trocado"] = True
        return apagar_real(entrada, agora)

    monkeypatch.setattr(lixeira.os, "lstat", lstat_com_identidade_nova)
    monkeypatch.setattr(lixeira, "_apagar", trocar_antes_de_apagar)
    resultado = _limpar(casa, limite_itens=1)
    assert resultado.itens_removidos == 0
    assert caminho.read_bytes() == b"novo e recente"


def test_throttle_sem_medir_nao_varre(tmp_path, monkeypatch):
    casa = _casa(tmp_path)
    _entrada(casa, "velho.bin", idade_dias=30)
    assert _limpar(casa).itens_removidos == 1
    monkeypatch.setattr(lixeira, "_entradas", lambda *a: (_ for _ in ()).throw(AssertionError("varreu")))
    resultado = _limpar(casa, agora=AGORA + 3600, medir_restantes=False)
    assert resultado.motivo == "já varrida nas últimas 24h"
