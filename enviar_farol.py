"""
Confere o CSV da Localiza e o coloca na FILA DE CARGAS do Farol de Preco.

Por que a fila e nao escrever direto em farol_localiza: a carga pela fila passa
pelas travas do ETL do Price Intelligence (etl/carga_nova.py -- recusa fonte que
encolheu mais de 10%) e guarda a base no acervo (bases_base/N). Escrever direto no
banco pularia as duas coisas, e preco no banco sem o arquivo no acervo e revertido
em silencio na carga seguinte.

O caminho e o mesmo que a aba /bases do Farol faz:
    este script -> bucket privado `farol-bases` (Storage) -> linha em `farol_cargas`
    (estado "recebida") -> GitHub Action roda o ETL, confere e carrega. A Action e
    acionada na hora se houver CARGA_GITHUB_TOKEN; senao espera a "Carga agendada"
    do Farol (nominalmente de 20 em 20 min, dias uteis 8h-20h -- na pratica bem mais
    espacada: o GitHub atrasa/pula execucoes agendadas).

Credenciais: SUPA_PROJECTID e SUPA_SECRETKEY, no .env da raiz deste repo (gitignored)
ou no ambiente. A chave secreta tem acesso total ao banco: nunca vai pro git, nunca e
impressa por este modulo.

Uso manual:
    python enviar_farol.py --dry-run          # so confere o CSV, nao envia nada
    python enviar_farol.py --checar           # so confere se a chave do .env e a secreta
    python enviar_farol.py                    # confere e envia
    python enviar_farol.py --data 2026-12-06  # idem, com a data do ciclo no nome
    python enviar_farol.py --forcar           # envia mesmo reprovado (por sua conta)

Sem dependencias alem da biblioteca padrao.
"""

from __future__ import annotations

import argparse
import csv
import datetime
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from collections import Counter
from pathlib import Path

RAIZ = Path(__file__).resolve().parent
CAMINHO_RESULTADO = RAIZ / "saidas" / "resultado_localiza.csv"
CAMINHO_PLANO = RAIZ / "saidas" / "plano_localiza.csv"

CABECALHO = ["locadora", "modelo", "pintura", "pessoa",
             "prazo_meses", "franquia_km", "pmt_final", "km_excedente"]
BUCKET = "farol-bases"

# Quantos modelos do plano podem faltar no CSV (ficaram em "falhou") e ainda assim
# subir. O ETL do Farol apaga o que some da base, entao modelo faltando = modelo
# sumindo do Farol. Acima disso o robo prefere NAO subir e avisar.
TOLERANCIA_FALTANTES = 0.03

# Faixa de sanidade (observado: PMT 1.993..46.773; km excedente 0,23..7,35).
PMT_MIN, PMT_MAX = 500.0, 200_000.0
KM_EXC_MIN, KM_EXC_MAX = 0.01, 50.0


class ErroEnvio(RuntimeError):
    pass


# --------------------------------------------------------------------- conferencia

def validar(caminho_csv: Path = CAMINHO_RESULTADO,
            caminho_plano: Path | None = CAMINHO_PLANO) -> dict:
    """
    Devolve {"problemas": [...], "avisos": [...], "linhas", "modelos", "por_modelo"}.
    `problemas` nao vazio = NAO subir. `avisos` sobem junto, mas sao reportados.
    """
    problemas: list[str] = []
    avisos: list[str] = []
    rel = {"problemas": problemas, "avisos": avisos, "linhas": 0, "modelos": 0, "por_modelo": None}

    caminho_csv = Path(caminho_csv)
    if not caminho_csv.exists():
        problemas.append(f"arquivo nao existe: {caminho_csv}")
        return rel
    with open(caminho_csv, newline="", encoding="utf-8-sig") as f:
        leitor = csv.DictReader(f)
        if leitor.fieldnames != CABECALHO:
            problemas.append(f"cabecalho diferente do esperado: {leitor.fieldnames} (esperado {CABECALHO})")
            return rel
        linhas = list(leitor)
    rel["linhas"] = len(linhas)
    if not linhas:
        problemas.append("CSV sem nenhuma linha")
        return rel

    invalidas: list[str] = []
    chaves: Counter = Counter()
    por_modelo: Counter = Counter()
    for n, r in enumerate(linhas, start=2):  # linha 1 e o cabecalho
        modelo = (r["modelo"] or "").strip()
        try:
            prazo = int(r["prazo_meses"])
            franquia = int(r["franquia_km"])
            pmt = float(r["pmt_final"])
            km_exc = float(r["km_excedente"])
        except (TypeError, ValueError):
            invalidas.append(f"linha {n} ({modelo or '?'}): numero ilegivel")
            continue
        if (r["locadora"] or "").strip().lower() != "localiza":
            invalidas.append(f"linha {n} ({modelo or '?'}): locadora {r['locadora']!r}")
        if not modelo:
            invalidas.append(f"linha {n}: modelo vazio")
        if not (PMT_MIN <= pmt <= PMT_MAX):
            invalidas.append(f"linha {n} ({modelo}): PMT {pmt} fora da faixa {PMT_MIN:.0f}-{PMT_MAX:.0f}")
        if not (KM_EXC_MIN <= km_exc <= KM_EXC_MAX):
            invalidas.append(f"linha {n} ({modelo}): km excedente {km_exc} fora da faixa")
        chaves[(modelo, r["pessoa"], prazo, franquia)] += 1
        por_modelo[modelo] += 1
    if invalidas:
        problemas.append(f"{len(invalidas)} linha(s) invalida(s), ex.: " + "; ".join(invalidas[:3]))

    duplicadas = [k for k, c in chaves.items() if c > 1]
    if duplicadas:
        problemas.append(f"{len(duplicadas)} combinacao(oes) duplicada(s), ex.: {duplicadas[0]}")

    rel["modelos"] = len(por_modelo)
    if por_modelo:
        comum = Counter(por_modelo.values()).most_common(1)[0][0]
        rel["por_modelo"] = comum
        fora = [m for m, c in por_modelo.items() if c != comum]
        if fora:
            problemas.append(
                f"{len(fora)} modelo(s) com numero de linhas diferente do usual ({comum}), "
                f"ex.: {fora[0]!r} tem {por_modelo[fora[0]]}")

    if caminho_plano and Path(caminho_plano).exists():
        with open(caminho_plano, newline="", encoding="utf-8") as f:
            plano = {r["modelo"]: r["status"] for r in csv.DictReader(f)}
        faltam = [m for m in plano if m not in por_modelo]
        if plano:
            fracao = len(faltam) / len(plano)
            if fracao > TOLERANCIA_FALTANTES:
                problemas.append(
                    f"{len(faltam)} de {len(plano)} modelos ({fracao:.1%}) ficaram sem preco "
                    f"(tolerancia {TOLERANCIA_FALTANTES:.0%}), ex.: {faltam[0]!r}")
            elif faltam:
                avisos.append(f"{len(faltam)} modelo(s) do catalogo ficaram sem preco e vao SUMIR do Farol: "
                              + ", ".join(faltam[:5]) + ("..." if len(faltam) > 5 else ""))
        sobrando = [m for m in por_modelo if m not in plano]
        if sobrando:
            problemas.append(f"{len(sobrando)} modelo(s) no CSV que nao estao no plano (arquivos misturados?), "
                             f"ex.: {sobrando[0]!r}")
    return rel


# --------------------------------------------------------------------- credenciais

def carregar_env(arquivo: Path = RAIZ / ".env") -> dict:
    """Le .env (KEY=VALOR por linha) e deixa o ambiente do processo mandar por cima."""
    env: dict = {}
    if Path(arquivo).exists():
        for linha in open(arquivo, encoding="utf-8"):
            linha = linha.strip()
            if linha and not linha.startswith("#") and "=" in linha:
                k, v = linha.split("=", 1)
                env[k.strip()] = v.strip().strip('"').strip("'")
    for k in ("SUPA_PROJECTID", "SUPA_SECRETKEY", "CARGA_GITHUB_TOKEN", "CARGA_GITHUB_REPO"):
        if os.environ.get(k):
            env[k] = os.environ[k]
    return env


def _supabase(env: dict) -> tuple[str, dict]:
    faltam = [k for k in ("SUPA_PROJECTID", "SUPA_SECRETKEY") if not env.get(k)]
    if faltam:
        raise ErroEnvio(f"faltando no .env: {', '.join(faltam)}")
    base = f"https://{env['SUPA_PROJECTID']}.supabase.co"
    cab = {"apikey": env["SUPA_SECRETKEY"], "Authorization": f"Bearer {env['SUPA_SECRETKEY']}"}
    return base, cab


def checar_chave(env: dict | None = None) -> None:
    """
    Confere, SEM escrever nada, que SUPA_SECRETKEY e a chave SECRETA do projeto.

    Com a chave publica (sb_publishable_... / anon) a coleta inteira roda e o envio so
    morre no fim, com "new row violates row-level security policy" -- foi o que
    aconteceu no 1o ciclo real (2026-12-07, 4h30 de coleta e nada no Farol). Por isso o
    servico chama isto ao subir e antes de cada ciclo: o aviso sai na hora, nao 5h depois.
    O teste: ler o bucket privado. So a chave secreta o enxerga; a publica recebe
    "Bucket not found".
    """
    env = env if env is not None else carregar_env()
    base, cab = _supabase(env)
    if env["SUPA_SECRETKEY"].startswith("sb_publishable_"):
        raise ErroEnvio("a SUPA_SECRETKEY do .env e a chave PUBLICA (sb_publishable_...). "
                        "Troque pela SECRETA (sb_secret_...): Supabase > Project Settings > API Keys > Secret keys.")
    try:
        _http("GET", f"{base}/storage/v1/bucket/{BUCKET}", cab, timeout=30)
    except ErroEnvio as e:
        if "-> HTTP" not in str(e):
            raise  # sem rede: nao da pra afirmar nada sobre a chave
        raise ErroEnvio(f"a SUPA_SECRETKEY do .env nao e a chave secreta do projeto {env['SUPA_PROJECTID']} "
                        f"(nao enxerga o bucket {BUCKET}). Use a sb_secret_...: Supabase > Project Settings > "
                        f"API Keys > Secret keys. Detalhe: {e}") from e


def _http(metodo: str, url: str, cabecalhos: dict, corpo: bytes | None = None, timeout: int = 60) -> bytes:
    req = urllib.request.Request(url, data=corpo, method=metodo, headers=cabecalhos)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read()
    except urllib.error.HTTPError as e:
        # o corpo do erro nao tem a chave; mesmo assim so o comeco
        raise ErroEnvio(f"{metodo} {url.split('?')[0]} -> HTTP {e.code}: {e.read()[:300]!r}") from e
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise ErroEnvio(f"{metodo} {url.split('?')[0]} -> sem resposta ({e})") from e


# --------------------------------------------------------------------- envio

def disparar_carga(carga_id: int, caminho: str, env: dict) -> str:
    """
    Aciona a Action `carga.yml` do Farol na hora (workflow_dispatch), como a aba /bases faz.
    Devolve "disparada" ou "na fila". Falhar aqui NAO perde nada: a carga ja esta na fila
    e a Action agendada pega depois.

    Precisa de CARGA_GITHUB_TOKEN (token de escopo fino, so "Actions: write" no repo do
    Price Intelligence -- nao empurra codigo) e CARGA_GITHUB_REPO ("dono/repo"). Sem eles,
    a carga espera a Action agendada, cuja cadencia real e bem mais espacada que a nominal.
    """
    token, repo = env.get("CARGA_GITHUB_TOKEN"), env.get("CARGA_GITHUB_REPO")
    if not token or not repo:
        return "na fila"
    corpo = json.dumps({"ref": "main", "inputs": {"carga_id": str(carga_id), "caminho": caminho}}).encode()
    try:
        _http("POST", f"https://api.github.com/repos/{repo}/actions/workflows/carga.yml/dispatches",
              {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
               "X-GitHub-Api-Version": "2022-11-28", "Content-Type": "application/json",
               "User-Agent": "inovare-rpa-precos"}, corpo, timeout=30)
        return "disparada"
    except ErroEnvio as e:
        print(f"(nao consegui acionar a Action: {e}; a carga segue na fila)")
        return "na fila"


def enviar(caminho_csv: Path = CAMINHO_RESULTADO, *, data_iso: str | None = None,
           env: dict | None = None) -> tuple[int, str]:
    """
    Sobe o CSV pro bucket e abre a carga na fila. Devolve (id em farol_cargas, disparo),
    com disparo "disparada" (Action acionada na hora) ou "na fila" (espera a agendada).
    """
    env = env if env is not None else carregar_env()
    base, cab = _supabase(env)
    data_iso = data_iso or datetime.date.today().isoformat()
    dados = Path(caminho_csv).read_bytes()
    if not dados:
        raise ErroEnvio("arquivo vazio")

    # Nome exibido na aba /bases. Tem que terminar em .csv (a extensao vem dele). O ETL
    # reconhece a Localiza pelo CABECALHO, nao pelo nome.
    nome = f"Localiza robo {data_iso}.csv"
    seguro = re.sub(r"[^A-Za-z0-9._-]+", "_", nome)[-80:]
    caminho = f"{data_iso}/{int(time.time() * 1000)}-{seguro}"

    _http("POST", f"{base}/storage/v1/object/{BUCKET}/{caminho}",
          {**cab, "Content-Type": "text/csv"}, dados)

    corpo = json.dumps({"arquivo": nome, "caminho": caminho, "tamanho_bytes": len(dados),
                        "estado": "recebida", "autor": "robo-localiza"}).encode()
    resp = _http("POST", f"{base}/rest/v1/farol_cargas",
                 {**cab, "Content-Type": "application/json", "Prefer": "return=representation"}, corpo)
    try:
        carga_id = int(json.loads(resp)[0]["id"])
    except (ValueError, KeyError, IndexError, TypeError) as e:
        raise ErroEnvio(f"resposta inesperada ao abrir a carga: {resp[:200]!r}") from e
    return carga_id, disparar_carga(carga_id, caminho, env)


def conferir_carga(carga_id: int, env: dict | None = None) -> tuple[str, str | None]:
    """(estado, motivo) da carga: recebida | processando | carregada | recusada."""
    base, cab = _supabase(env if env is not None else carregar_env())
    resp = _http("GET", f"{base}/rest/v1/farol_cargas?id=eq.{int(carga_id)}&select=estado,motivo", cab, timeout=30)
    try:
        linha = json.loads(resp)[0]
        return linha["estado"], linha.get("motivo")
    except (ValueError, KeyError, IndexError, TypeError) as e:
        raise ErroEnvio(f"carga {carga_id} nao encontrada: {resp[:200]!r}") from e


# --------------------------------------------------------------------- linha de comando

def _relatorio(rel: dict) -> str:
    cab = f"{rel['linhas']} linhas, {rel['modelos']} modelos, {rel['por_modelo']} linhas/modelo"
    partes = [cab]
    partes += [f"  PROBLEMA: {p}" for p in rel["problemas"]]
    partes += [f"  aviso: {a}" for a in rel["avisos"]]
    if not rel["problemas"]:
        partes.append("  conferencia OK")
    return "\n".join(partes)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--csv", type=Path, default=CAMINHO_RESULTADO)
    ap.add_argument("--plano", type=Path, default=CAMINHO_PLANO)
    ap.add_argument("--dry-run", action="store_true", help="so confere; nao envia")
    ap.add_argument("--forcar", action="store_true", help="envia mesmo com problemas na conferencia")
    ap.add_argument("--checar", action="store_true", help="so confere se a chave do .env e a secreta; nao envia")
    ap.add_argument("--data", default=None,
                    help="AAAA-MM-DD do ciclo (vai no nome do arquivo no Farol; padrao: hoje). "
                         "Ex.: reenviar a coleta da noite de ontem com --data de ontem")
    a = ap.parse_args(argv)

    if a.data:
        try:
            datetime.date.fromisoformat(a.data)
        except ValueError:
            print(f"--data invalida: {a.data!r} (use AAAA-MM-DD)")
            return 2
    if a.checar or not a.dry_run:
        try:
            checar_chave()
        except ErroEnvio as e:
            print(f"CHAVE: {e}")
            return 2
        print("chave OK (secreta do projeto certo).")
        if a.checar:
            return 0

    rel = validar(a.csv, a.plano)
    print(_relatorio(rel))
    if a.dry_run:
        return 1 if rel["problemas"] else 0
    if rel["problemas"] and not a.forcar:
        print("NAO enviado (use --forcar se tiver certeza).")
        return 1
    try:
        carga_id, disparo = enviar(a.csv, data_iso=a.data)
    except ErroEnvio as e:
        print(f"ERRO ao enviar: {e}")
        return 2
    print(f"enviado: carga {carga_id} na fila do Farol ({disparo}).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
