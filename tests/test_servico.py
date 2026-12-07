"""
Testes do que roda sem portal e sem Chrome: conferencia do CSV, agenda do ciclo
diario e envio ao Farol (rede simulada).

    .venv/bin/python -m unittest discover -s tests -t . -v
"""

from __future__ import annotations

import csv
import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import enviar_farol
import servico_localiza as srv

CAB = enviar_farol.CABECALHO


def escrever_csv(pasta: Path, modelos: dict[str, int], *, cabecalho=CAB, ajusta=None) -> Path:
    """modelos = {nome: n de linhas}. `ajusta(linhas)` deixa o teste estragar o CSV."""
    linhas = []
    for nome, n in modelos.items():
        for i in range(n):
            linhas.append({"locadora": "localiza", "modelo": nome, "pintura": "PINTURA SOLIDA",
                           "pessoa": "juridica", "prazo_meses": 12 + (i // 12) * 6, "franquia_km": 500 + (i % 12) * 250,
                           "pmt_final": 3000.0 + i, "km_excedente": 1.5})
    if ajusta:
        ajusta(linhas)
    caminho = pasta / "resultado.csv"
    with open(caminho, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cabecalho, extrasaction="ignore")
        w.writeheader()
        w.writerows(linhas)
    return caminho


def escrever_plano(pasta: Path, modelos: list[str], concluidos: set[str]) -> Path:
    caminho = pasta / "plano.csv"
    with open(caminho, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["modelo", "status", "tentativas"])
        for m in modelos:
            w.writerow([m, "concluido" if m in concluidos else "falhou", 0])
    return caminho


class TestValidar(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)

    def test_csv_bom_passa(self):
        csv_ = escrever_csv(self.dir, {"A": 51, "B": 51, "C": 51})
        plano = escrever_plano(self.dir, ["A", "B", "C"], {"A", "B", "C"})
        rel = enviar_farol.validar(csv_, plano)
        self.assertEqual(rel["problemas"], [])
        self.assertEqual((rel["linhas"], rel["modelos"], rel["por_modelo"]), (153, 3, 51))

    def test_cabecalho_errado(self):
        csv_ = escrever_csv(self.dir, {"A": 51}, cabecalho=CAB[:-1])
        self.assertTrue(any("cabecalho" in p for p in enviar_farol.validar(csv_, None)["problemas"]))

    def test_pmt_zerado_reprova(self):
        def zera(linhas):
            linhas[5]["pmt_final"] = 0.0
        rel = enviar_farol.validar(escrever_csv(self.dir, {"A": 51}, ajusta=zera), None)
        self.assertTrue(any("fora da faixa" in p for p in rel["problemas"]))

    def test_duplicata_reprova(self):
        def duplica(linhas):
            linhas[1].update({k: linhas[0][k] for k in ("prazo_meses", "franquia_km")})
        rel = enviar_farol.validar(escrever_csv(self.dir, {"A": 51}, ajusta=duplica), None)
        self.assertTrue(any("duplicada" in p for p in rel["problemas"]))

    def test_modelo_com_linhas_a_menos_reprova(self):
        rel = enviar_farol.validar(escrever_csv(self.dir, {"A": 51, "B": 51, "C": 40}), None)
        self.assertTrue(any("numero de linhas diferente" in p for p in rel["problemas"]))

    def test_locadora_errada_reprova(self):
        def troca(linhas):
            linhas[0]["locadora"] = "movida"
        rel = enviar_farol.validar(escrever_csv(self.dir, {"A": 51}, ajusta=troca), None)
        self.assertTrue(any("locadora" in p for p in rel["problemas"]))

    def test_faltantes_acima_da_tolerancia_reprova(self):
        nomes = [f"M{i}" for i in range(20)]
        csv_ = escrever_csv(self.dir, {n: 51 for n in nomes[:18]})            # 2 de 20 = 10% faltando
        plano = escrever_plano(self.dir, nomes, set(nomes[:18]))
        self.assertTrue(any("ficaram sem preco" in p for p in enviar_farol.validar(csv_, plano)["problemas"]))

    def test_faltante_dentro_da_tolerancia_sobe_com_aviso(self):
        nomes = [f"M{i}" for i in range(50)]
        csv_ = escrever_csv(self.dir, {n: 51 for n in nomes[:49]})            # 1 de 50 = 2% faltando
        plano = escrever_plano(self.dir, nomes, set(nomes[:49]))
        rel = enviar_farol.validar(csv_, plano)
        self.assertEqual(rel["problemas"], [])
        self.assertEqual(len(rel["avisos"]), 1)

    def test_modelo_fora_do_plano_reprova(self):
        csv_ = escrever_csv(self.dir, {"A": 51, "B": 51})
        plano = escrever_plano(self.dir, ["A"], {"A"})
        self.assertTrue(any("nao estao no plano" in p for p in enviar_farol.validar(csv_, plano)["problemas"]))


class TestAgenda(unittest.TestCase):
    H = dt.time(20, 0)

    def test_referencia_antes_e_depois_da_hora(self):
        self.assertEqual(srv.referencia(dt.datetime(2026, 12, 7, 19, 59), self.H), dt.date(2026, 12, 6))
        self.assertEqual(srv.referencia(dt.datetime(2026, 12, 7, 20, 0), self.H), dt.date(2026, 12, 7))

    def test_primeira_instalacao_so_roda_no_proximo_horario(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(srv, "ESTADO", Path(d) / "estado.json"):
            for instalou_as in (dt.datetime(2026, 12, 7, 14, 0), dt.datetime(2026, 12, 7, 21, 0)):
                estado = srv.ler_estado(instalou_as, self.H)
                self.assertFalse(srv.ciclo_devido(instalou_as, estado, self.H), "nao pode disparar ao subir")
                proximo_20h = dt.datetime(instalou_as.year, instalou_as.month, instalou_as.day, 20, 1)
                if instalou_as.hour >= 20:
                    proximo_20h += dt.timedelta(days=1)
                self.assertTrue(srv.ciclo_devido(proximo_20h, estado, self.H))

    def test_ciclo_devido_depois_das_20h(self):
        estado = {"ultimo_ok": "2026-12-06"}
        self.assertFalse(srv.ciclo_devido(dt.datetime(2026, 12, 7, 19, 0), estado, self.H))   # ref = dia 6, ja feito
        self.assertTrue(srv.ciclo_devido(dt.datetime(2026, 12, 7, 20, 1), estado, self.H))    # ref = dia 7

    def test_ciclo_atrasado_roda_na_madrugada(self):
        # login caiu as 20h do dia 7 e voltou as 3h: ainda deve o ciclo do dia 7
        estado = {"ultimo_ok": "2026-12-06"}
        self.assertTrue(srv.ciclo_devido(dt.datetime(2026, 12, 8, 3, 0), estado, self.H))

    def test_depois_de_feito_nao_repete(self):
        estado = {"ultimo_ok": "2026-12-07"}
        self.assertFalse(srv.ciclo_devido(dt.datetime(2026, 12, 8, 3, 0), estado, self.H))
        self.assertFalse(srv.ciclo_devido(dt.datetime(2026, 12, 8, 19, 0), estado, self.H))

    def test_espera_apos_falha_e_limite_de_tentativas(self):
        agora = dt.datetime(2026, 12, 7, 21, 0)
        estado = {"ultimo_ok": "2026-12-06",
                  "ciclo": {"referencia": "2026-12-07", "n": 1, "proxima": (agora + dt.timedelta(minutes=30)).isoformat()}}
        self.assertFalse(srv.ciclo_devido(agora, estado, self.H))                             # esperando os 30 min
        self.assertTrue(srv.ciclo_devido(agora + dt.timedelta(minutes=31), estado, self.H))   # passou
        estado["ciclo"]["n"] = srv.MAX_TENTATIVAS_POR_DIA
        self.assertFalse(srv.ciclo_devido(agora + dt.timedelta(hours=2), estado, self.H))     # desistiu do dia
        # ...mas o dia seguinte comeca limpo
        self.assertTrue(srv.ciclo_devido(dt.datetime(2026, 12, 8, 20, 1), estado, self.H))


class TestTrava(unittest.TestCase):
    def test_segunda_instancia_espera_e_assume_quando_a_primeira_sai(self):
        porta = 19399  # porta de teste, longe das do cofre
        primeira = srv.trava_instancia_unica(porta)
        tentativas = []

        class Desistiu(Exception):
            pass

        def dorme(_s):
            tentativas.append(1)
            raise Desistiu  # sem isso a segunda esperaria para sempre (e o certo em producao)

        with mock.patch.object(srv.time, "sleep", dorme), mock.patch.object(srv, "log"):
            with self.assertRaises(Desistiu):
                srv.trava_instancia_unica(porta)          # primeira viva -> segunda espera
        self.assertEqual(len(tentativas), 1)
        primeira.close()                                  # primeira "morreu"
        segunda = srv.trava_instancia_unica(porta)        # agora a segunda assume
        segunda.close()


class TestEnvio(unittest.TestCase):
    ENV = {"SUPA_PROJECTID": "projx", "SUPA_SECRETKEY": "chave-secreta-xyz"}

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.csv = escrever_csv(Path(self._tmp.name), {"A": 51})

    def test_sobe_arquivo_e_abre_carga_sem_token_fica_na_fila(self):
        chamadas = []

        def falso(metodo, url, cab, corpo=None, timeout=60):
            chamadas.append((metodo, url, corpo))
            return json.dumps([{"id": 42}]).encode() if "farol_cargas" in url else b"{}"

        with mock.patch.object(enviar_farol, "_http", falso):
            carga_id, disparo = enviar_farol.enviar(self.csv, data_iso="2026-12-07", env=dict(self.ENV))
        self.assertEqual((carga_id, disparo), (42, "na fila"))
        self.assertEqual(len(chamadas), 2)
        self.assertIn("/storage/v1/object/farol-bases/2026-12-07/", chamadas[0][1])
        corpo = json.loads(chamadas[1][2])
        self.assertEqual((corpo["estado"], corpo["autor"], corpo["arquivo"]),
                         ("recebida", "robo-localiza", "Localiza robo 2026-12-07.csv"))
        self.assertEqual(corpo["tamanho_bytes"], self.csv.stat().st_size)

    def test_com_token_aciona_a_action(self):
        chamadas = []

        def falso(metodo, url, cab, corpo=None, timeout=60):
            chamadas.append(url)
            return json.dumps([{"id": 7}]).encode() if "farol_cargas" in url else b""

        env = {**self.ENV, "CARGA_GITHUB_TOKEN": "tok", "CARGA_GITHUB_REPO": "dono/repo"}
        with mock.patch.object(enviar_farol, "_http", falso):
            _, disparo = enviar_farol.enviar(self.csv, data_iso="2026-12-07", env=env)
        self.assertEqual(disparo, "disparada")
        self.assertTrue(chamadas[-1].endswith("/repos/dono/repo/actions/workflows/carga.yml/dispatches"))

    def test_disparo_que_falha_nao_perde_a_carga(self):
        def falso(metodo, url, cab, corpo=None, timeout=60):
            if "github.com" in url:
                raise enviar_farol.ErroEnvio("HTTP 403")
            return json.dumps([{"id": 9}]).encode() if "farol_cargas" in url else b""

        env = {**self.ENV, "CARGA_GITHUB_TOKEN": "tok", "CARGA_GITHUB_REPO": "dono/repo"}
        with mock.patch.object(enviar_farol, "_http", falso):
            self.assertEqual(enviar_farol.enviar(self.csv, data_iso="2026-12-07", env=env), (9, "na fila"))

    def test_sem_credencial_avisa_sem_vazar(self):
        with self.assertRaises(enviar_farol.ErroEnvio) as cm:
            enviar_farol.enviar(self.csv, env={"SUPA_PROJECTID": "x"})
        self.assertIn("SUPA_SECRETKEY", str(cm.exception))

    def test_erro_http_nao_contem_a_chave(self):
        import urllib.error
        import io
        erro = urllib.error.HTTPError("u", 401, "x", {}, io.BytesIO(b"negado"))
        with mock.patch("urllib.request.urlopen", side_effect=erro):
            with self.assertRaises(enviar_farol.ErroEnvio) as cm:
                enviar_farol._http("POST", "https://projx.supabase.co/rest/v1/farol_cargas?x=1",
                                   {"apikey": self.ENV["SUPA_SECRETKEY"]})
        self.assertNotIn(self.ENV["SUPA_SECRETKEY"], str(cm.exception))


class TestChave(unittest.TestCase):
    """1o ciclo real (2026-12-07): chave publica no .env -> 4h30 de coleta e envio negado no fim."""

    def test_chave_publica_reprova_sem_ir_a_rede(self):
        env = {"SUPA_PROJECTID": "projx", "SUPA_SECRETKEY": "sb_publishable_abc123"}
        with mock.patch.object(enviar_farol, "_http", side_effect=AssertionError("nao devia chamar")):
            with self.assertRaises(enviar_farol.ErroEnvio) as cm:
                enviar_farol.checar_chave(env)
        self.assertIn("PUBLICA", str(cm.exception))
        self.assertNotIn("abc123", str(cm.exception))

    def test_chave_sem_acesso_ao_bucket_reprova(self):
        env = {"SUPA_PROJECTID": "projx", "SUPA_SECRETKEY": "eyJqualquer.coisa.aqui"}
        negado = enviar_farol.ErroEnvio("GET https://projx.supabase.co/storage/v1/bucket/farol-bases -> HTTP 400: b'Bucket not found'")
        with mock.patch.object(enviar_farol, "_http", side_effect=negado):
            with self.assertRaises(enviar_farol.ErroEnvio) as cm:
                enviar_farol.checar_chave(env)
        self.assertIn("nao e a chave secreta", str(cm.exception))
        self.assertNotIn("eyJqualquer", str(cm.exception))

    def test_chave_secreta_passa_e_so_le(self):
        chamadas = []
        env = {"SUPA_PROJECTID": "projx", "SUPA_SECRETKEY": "sb_secret_xyz"}
        with mock.patch.object(enviar_farol, "_http", lambda m, u, c, corpo=None, timeout=60: chamadas.append((m, u)) or b"{}"):
            enviar_farol.checar_chave(env)
        self.assertEqual(chamadas, [("GET", "https://projx.supabase.co/storage/v1/bucket/farol-bases")])

    def test_sem_rede_nao_acusa_a_chave(self):
        env = {"SUPA_PROJECTID": "projx", "SUPA_SECRETKEY": "sb_secret_xyz"}
        sem_rede = enviar_farol.ErroEnvio("GET https://projx.supabase.co/storage/v1/bucket/farol-bases -> sem resposta (timeout)")
        with mock.patch.object(enviar_farol, "_http", side_effect=sem_rede):
            with self.assertRaises(enviar_farol.ErroEnvio) as cm:
                enviar_farol.checar_chave(env)
        self.assertNotIn("nao e a chave secreta", str(cm.exception))
        estado = {"alertas": {}}
        with mock.patch.object(enviar_farol, "checar_chave", side_effect=sem_rede), \
                mock.patch.object(srv, "salvar_estado"):
            self.assertIsNone(srv.avisar_se_chave_errada(estado))
        self.assertEqual(estado["alertas"], {})

    def test_servico_avisa_chave_errada(self):
        estado = {"alertas": {}}
        with mock.patch.object(enviar_farol, "checar_chave", side_effect=enviar_farol.ErroEnvio("chave PUBLICA")), \
                mock.patch.object(srv, "salvar_estado"), \
                mock.patch.object(srv.subprocess, "run"):
            self.assertFalse(srv.avisar_se_chave_errada(estado))
        self.assertIn("chave", estado["alertas"])

    def test_cli_envia_com_a_data_do_ciclo(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        csv_ = escrever_csv(Path(tmp.name), {"A": 51})
        with mock.patch.object(enviar_farol, "checar_chave"), \
                mock.patch.object(enviar_farol, "enviar", return_value=(5, "na fila")) as env_, \
                mock.patch("builtins.print"):
            self.assertEqual(enviar_farol.main(["--csv", str(csv_), "--plano", str(csv_) + ".nao",
                                                "--data", "2026-12-06"]), 0)
        self.assertEqual(env_.call_args.kwargs["data_iso"], "2026-12-06")

    def test_cli_nao_envia_com_chave_errada(self):
        with mock.patch.object(enviar_farol, "checar_chave", side_effect=enviar_farol.ErroEnvio("x")), \
                mock.patch.object(enviar_farol, "enviar", side_effect=AssertionError("nao devia enviar")), \
                mock.patch("builtins.print"):
            self.assertEqual(enviar_farol.main(["--data", "2026-12-06"]), 2)


if __name__ == "__main__":
    unittest.main()
