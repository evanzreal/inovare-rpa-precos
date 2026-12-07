"""
Servico da Localiza: fica ligado para sempre e faz tudo sozinho.

    python servico_localiza.py                  # o normal: roda e fica rodando
    python servico_localiza.py --rodar-agora    # faz um ciclo ja (1o teste acompanhado)
    python servico_localiza.py --testar-clique  # confere o clique de vigia e sai

O que ele faz, em loop:

 1. COFRE   Sobe (se nao estiver no ar) um Chrome so da Localiza, com perfil e porta
            proprios (ver cofre.py), e conecta nele. O login vive nesse Chrome, nao
            neste processo: reiniciar/atualizar este servico NAO desloga.
 2. VIGIA   A cada KEEPALIVE_MIN (10) minutos recarrega o portal e clica na caixa de
            busca, para a sessao nao expirar por inatividade. Isso tambem e a checagem
            de que o login continua de pe.
 3. CICLO   Todo dia as HORA_DIARIA (20:00) coleta o catalogo inteiro da Localiza
            (~4h30), confere o CSV e sobe pra fila de cargas do Farol (enviar_farol.py).
            Com CARGA_GITHUB_TOKEN a carga e acionada na hora (~1 min); sem ele espera
            a Action agendada do Farol, que na pratica roda poucas vezes por dia.
 4. CONFERE Depois de subir, acompanha a carga no Farol e avisa se foi recusada.

QUANDO PRECISA DE VOCE: so quando o login cai (portal pediu login de novo, Chrome
foi fechado, PC reiniciou). Ai ele AVISA e fica esperando; voce entra na janela do
Chrome, loga (usuario, senha, aprovacao no celular) e ele retoma sozinho -- inclusive
um ciclo atrasado, de onde parou.

Avisos: sempre no log; no Mac tambem notificacao do sistema; e, se ALERTA_WEBHOOK_URL
estiver no .env, um POST de texto simples nessa URL (serve para ntfy.sh, por exemplo).

Configuracao (.env na raiz ou variaveis de ambiente), tudo opcional exceto SUPA_*:
    SUPA_PROJECTID, SUPA_SECRETKEY   banco do Farol (ver enviar_farol.py)
    CARGA_GITHUB_TOKEN, CARGA_GITHUB_REPO   aciona a carga na hora (recomendado)
    HORA_DIARIA=20:00                 hora local do PC em que o ciclo comeca
    KEEPALIVE_MIN=10                  de quantos em quantos minutos o clique de vigia
    ALERTA_WEBHOOK_URL=               URL que recebe o texto dos avisos (opcional)
    COFRE_PORTA / COFRE_PERFIL / CHROME_PATH   ver cofre.py

O relogio e o do PC: se ele nao estiver em horario de Brasilia, ajuste HORA_DIARIA.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request

from playwright.sync_api import sync_playwright

import cofre
import enviar_farol
from precificacao.localiza.caminho import (
    CAMINHO_PLANO, CAMINHO_RESULTADO, SAIDA_DIR, Localiza, SessaoExpirada,
)

ESTADO = SAIDA_DIR / "estado_servico.json"
HISTORICO = SAIDA_DIR / "historico"

MAX_TENTATIVAS_POR_DIA = 3        # tentativas de ciclo por dia (queda de login nao conta)
ESPERA_APOS_FALHA_MIN = 30
CHECA_LOGIN_DESLOGADO_S = 15      # deslogado: olha (sem mexer na pagina) de 15 em 15 s
LEMBRETE_DESLOGADO_MIN = 120
CHECA_CARGA_MIN = 10
DESISTE_DA_CARGA_DIAS = 3

_ENV = enviar_farol.carregar_env()


def cfg(chave: str, padrao: str) -> str:
    return os.environ.get(chave) or _ENV.get(chave) or padrao


def log(msg: str) -> None:
    print(f"[{dt.datetime.now():%Y-%m-%d %H:%M:%S}] {msg}", flush=True)


# --------------------------------------------------------------------- agenda (puro)

def parse_hora(txt: str) -> dt.time:
    h, m = txt.strip().split(":")
    return dt.time(int(h), int(m))


def referencia(agora: dt.datetime, hora: dt.time) -> dt.date:
    """
    A que dia pertence o ciclo que "deveria ter rodado ate agora". Antes das 20h ainda
    vale o ciclo de ontem: se o PC ficou deslogado/desligado as 20h, o ciclo atrasado
    roda assim que o login voltar, em vez de esperar o proximo 20h.
    """
    return agora.date() if agora.time() >= hora else agora.date() - dt.timedelta(days=1)


def ciclo_devido(agora: dt.datetime, estado: dict, hora: dt.time) -> bool:
    ref = referencia(agora, hora).isoformat()
    if (estado.get("ultimo_ok") or "") >= ref:
        return False
    c = estado.get("ciclo") or {}
    if c.get("referencia") == ref:
        if c.get("n", 0) >= MAX_TENTATIVAS_POR_DIA:
            return False
        if c.get("proxima") and agora < dt.datetime.fromisoformat(c["proxima"]):
            return False
    return True


# --------------------------------------------------------------------- estado

def ler_estado(agora: dt.datetime, hora: dt.time) -> dict:
    if ESTADO.exists():
        try:
            return json.loads(ESTADO.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            log(f"AVISO: {ESTADO.name} ilegivel; comecando estado novo")
    # Primeira instalacao: a referencia de agora conta como "ja feita", entao o 1o ciclo
    # e o PROXIMO horario diario -- nunca um ciclo de 4h30 disparado no instante em que
    # o servico sobe. Para rodar ja (1o teste acompanhado): --rodar-agora.
    return {"ultimo_ok": referencia(agora, hora).isoformat(), "ciclo": None, "carga": None,
            "logado": None, "alertas": {}}


def salvar_estado(estado: dict) -> None:
    SAIDA_DIR.mkdir(exist_ok=True)
    tmp = ESTADO.with_suffix(".tmp")
    tmp.write_text(json.dumps(estado, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, ESTADO)


# --------------------------------------------------------------------- avisos

def alertar(estado: dict, texto: str, chave: str, cada_min: int = 0) -> None:
    """Sempre no log; notificacao/webhook sao best-effort. `cada_min` evita repetir o mesmo aviso."""
    agora = dt.datetime.now()
    visto = estado.setdefault("alertas", {}).get(chave)
    if cada_min and visto and agora - dt.datetime.fromisoformat(visto) < dt.timedelta(minutes=cada_min):
        return
    estado["alertas"][chave] = agora.isoformat()
    log(f"ALERTA [{chave}] {texto}")
    if sys.platform == "darwin":
        try:  # o texto vai como argumento do script, nunca dentro dele
            subprocess.run(["osascript", "-e", "on run argv", "-e",
                            'display notification (item 1 of argv) with title "Localiza RPA"',
                            "-e", "end run", texto], timeout=10, check=False)
        except Exception:
            pass
    url = cfg("ALERTA_WEBHOOK_URL", "")
    if url:
        try:
            req = urllib.request.Request(url, data=f"Localiza RPA: {texto}".encode("utf-8"), method="POST")
            urllib.request.urlopen(req, timeout=10).close()
        except Exception as e:
            log(f"(webhook de alerta falhou: {e})")


def trava_instancia_unica(porta: int | None = None, espera_s: int = 30):
    """
    Um servico por cofre. Dois servicos no mesmo Chrome rodariam dois ciclos ao mesmo
    tempo no mesmo plano. A trava e uma porta local (COFRE_PORTA + 1000): o sistema a
    solta sozinho quando o processo morre, entao nunca sobra trava velha. Se ja houver
    um servico rodando, este ESPERA ele sair (ex.: o do terminal, quando o LaunchAgent
    sobe) em vez de rodar junto. Devolve o socket: guarde a referencia enquanto viver.
    """
    import socket
    porta = porta or cofre.PORTA + 1000
    avisou = False
    while True:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            s.bind((cofre.HOST, porta))
            s.listen(1)
            return s
        except OSError:
            s.close()
            if not avisou:
                log(f"ja existe um servico_localiza rodando (trava na porta {porta}); "
                    "espero ele sair antes de comecar.")
                avisou = True
            time.sleep(espera_s)


def manter_acordado() -> None:
    """PC que dorme derruba o clique de vigia e o ciclo. Segura o sistema acordado enquanto o servico vive."""
    try:
        if sys.platform == "darwin":
            subprocess.Popen(["caffeinate", "-i", "-w", str(os.getpid())])
        elif sys.platform == "win32":
            import ctypes
            ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | 0x00000001)  # CONTINUOUS | SYSTEM_REQUIRED
    except Exception as e:
        log(f"AVISO: nao consegui impedir o PC de dormir ({e}); configure isso nas opcoes de energia")


# --------------------------------------------------------------------- login

def registrar_login(estado: dict, logado: bool) -> None:
    antes = estado.get("logado")
    estado["logado"] = logado
    if logado:
        if antes is False:
            alertar(estado, "voltou a ficar logado; retomando.", "login-ok")
    else:
        if antes is not False:
            alertar(estado, "DESLOGADO da Localiza. Entre na janela do Chrome dedicado e faca login "
                            "(usuario, senha e aprovacao no celular). O servico retoma sozinho.",
                    "deslogado")
        else:
            alertar(estado, "continua DESLOGADO da Localiza -- faca login na janela do Chrome dedicado.",
                    "deslogado", cada_min=LEMBRETE_DESLOGADO_MIN)
    salvar_estado(estado)


# --------------------------------------------------------------------- ciclo

def arquivar_saidas() -> None:
    """Novo ciclo = o plano e o resultado anteriores vao pro historico (nunca apagados)."""
    existentes = [a for a in (CAMINHO_PLANO, CAMINHO_RESULTADO) if a.exists()]
    if not existentes:
        return
    destino = HISTORICO / dt.datetime.now().strftime("%Y-%m-%d_%H%M")
    destino.mkdir(parents=True, exist_ok=True)
    for a in existentes:
        shutil.move(str(a), str(destino / a.name))
    log(f"ciclo anterior arquivado em {destino}")


def _falha(estado: dict, ciclo: dict, motivo: str) -> None:
    ciclo["proxima"] = (dt.datetime.now() + dt.timedelta(minutes=ESPERA_APOS_FALHA_MIN)).isoformat()
    if ciclo["n"] >= MAX_TENTATIVAS_POR_DIA:
        alertar(estado, f"ciclo {ciclo['referencia']} FALHOU ({ciclo['n']}/{MAX_TENTATIVAS_POR_DIA}) e "
                        f"desisti por hoje: {motivo}", f"ciclo-{ciclo['referencia']}")
    else:
        alertar(estado, f"ciclo {ciclo['referencia']} falhou (tentativa {ciclo['n']}/{MAX_TENTATIVAS_POR_DIA}); "
                        f"tento de novo em {ESPERA_APOS_FALHA_MIN} min: {motivo}", f"ciclo-{ciclo['referencia']}")
    salvar_estado(estado)


def avisar_se_chave_errada(estado: dict, complemento: str = "") -> bool | None:
    """
    Avisa NA HORA se a chave do Supabase no .env nao serve para enviar (ex.: colaram a
    publica no lugar da secreta) -- senao o erro so aparece no fim de 4h30 de coleta.
    True = chave OK; False = chave errada (avisou); None = sem rede, nao deu pra saber.
    """
    try:
        enviar_farol.checar_chave()
        return True
    except enviar_farol.ErroEnvio as e:
        if "sem resposta" in str(e):
            log(f"(nao consegui conferir a chave do Farol agora: {e})")
            return None
        alertar(estado, f"o envio ao Farol VAI FALHAR: {e} {complemento}".strip(), "chave")
        salvar_estado(estado)
        return False


def rodar_ciclo(context, estado: dict, ref: str) -> None:
    ciclo = estado.get("ciclo")
    if not ciclo or ciclo["referencia"] != ref:
        arquivar_saidas()
        ciclo = estado["ciclo"] = {"referencia": ref, "coletado": False, "n": 0, "proxima": None}
    ciclo["n"] += 1
    ciclo["proxima"] = None
    salvar_estado(estado)
    log(f"=== ciclo {ref}: tentativa {ciclo['n']}/{MAX_TENTATIVAS_POR_DIA} "
        f"({'so envio' if ciclo['coletado'] else 'coleta + envio'}) ===")

    if not ciclo["coletado"]:
        avisar_se_chave_errada(estado, f"A coleta roda mesmo assim; depois de corrigir o .env, envie com "
                                       f"`enviar_farol.py --data {ref}`.")
        try:
            Localiza().coletar(context, esperar_login_s=20)
        except SessaoExpirada as e:
            ciclo["n"] -= 1  # queda de login nao e defeito do codigo: nao gasta tentativa
            registrar_login(estado, False)
            log(f"coleta interrompida: sessao expirada ({e}). O plano ficou salvo; retoma depois do login.")
            return
        except Exception as e:
            _falha(estado, ciclo, f"coleta: {type(e).__name__}: {e}")
            return

        rel = enviar_farol.validar(CAMINHO_RESULTADO, CAMINHO_PLANO)
        log("conferencia do CSV:\n" + enviar_farol._relatorio(rel))
        if rel["problemas"]:
            _falha(estado, ciclo, "conferencia reprovou o CSV: " + "; ".join(rel["problemas"]))
            return
        for aviso in rel["avisos"]:
            alertar(estado, aviso, f"aviso-{ref}")
        ciclo["coletado"] = True
        salvar_estado(estado)

    try:
        carga_id, disparo = enviar_farol.enviar(CAMINHO_RESULTADO, data_iso=ref)
    except enviar_farol.ErroEnvio as e:
        _falha(estado, ciclo, f"envio: {e}")
        return
    estado["ultimo_ok"] = ref
    estado["ciclo"] = None
    estado["carga"] = {"id": carga_id, "referencia": ref, "conferida": False,
                       "criada_em": dt.datetime.now().isoformat(), "ultima_checagem": None}
    salvar_estado(estado)
    quando = ("A carga foi acionada agora; deve entrar em ~1 minuto." if disparo == "disparada" else
              "Entra na proxima passada da Action agendada do Farol (pode levar horas; "
              "configure CARGA_GITHUB_TOKEN para entrar na hora).")
    alertar(estado, f"ciclo {ref} coletado e enviado ao Farol (carga {carga_id}). {quando}", f"ciclo-{ref}")


def conferir_carga_pendente(estado: dict) -> None:
    c = estado.get("carga")
    if not c or c.get("conferida"):
        return
    agora = dt.datetime.now()
    if c.get("ultima_checagem") and agora - dt.datetime.fromisoformat(c["ultima_checagem"]) < dt.timedelta(minutes=CHECA_CARGA_MIN):
        return
    c["ultima_checagem"] = agora.isoformat()
    try:
        situacao, motivo = enviar_farol.conferir_carga(c["id"])
    except enviar_farol.ErroEnvio as e:
        log(f"(nao consegui conferir a carga {c['id']}: {e})")
        situacao, motivo = None, None
    if situacao == "carregada":
        alertar(estado, f"Farol ATUALIZADO: a carga {c['id']} (ciclo {c['referencia']}) foi carregada.", f"carga-{c['id']}")
        c["conferida"] = True
    elif situacao == "recusada":
        alertar(estado, f"Farol RECUSOU a carga {c['id']} (ciclo {c['referencia']}): {motivo}", f"carga-{c['id']}")
        c["conferida"] = True
    elif agora - dt.datetime.fromisoformat(c["criada_em"]) > dt.timedelta(days=DESISTE_DA_CARGA_DIAS):
        alertar(estado, f"a carga {c['id']} segue '{situacao}' ha mais de {DESISTE_DA_CARGA_DIAS} dias -- "
                        "confira a aba /bases e a Action do Farol.", f"carga-{c['id']}")
        c["conferida"] = True
    salvar_estado(estado)


# --------------------------------------------------------------------- laco principal

def diagnostico() -> int:
    """So olha: lista as abas do Chrome dedicado e se cada uma esta logada. Nao navega."""
    if not cofre.chrome_no_ar():
        print(f"o Chrome dedicado NAO esta no ar (porta {cofre.PORTA}).")
        return 1
    with sync_playwright() as p:
        _, context = cofre.conectar(p)
        for linha in cofre.descrever_abas(context):
            print(linha)
    if ESTADO.exists():
        e = json.loads(ESTADO.read_text(encoding="utf-8"))
        print(f"estado do servico: logado={e.get('logado')} ultimo_ok={e.get('ultimo_ok')} ciclo={e.get('ciclo')}")
    return 0


def testar_clique() -> int:
    with sync_playwright() as p:
        _, context = cofre.conectar(p)
        vigia = cofre.aba_vigia(context)
        if not cofre.esta_logado(vigia):
            print("NAO esta logado nessa janela do Chrome dedicado: faca login nela e rode de novo.")
            return 1
        ok = cofre.clique_de_vigia(vigia)
        print("clique de vigia OK (recarregou o portal e clicou na caixa de busca)." if ok
              else "clique de vigia FALHOU: apos recarregar o portal nao apareceu a home logada.")
        return 0 if ok else 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Servico da Localiza (cofre de login + ciclo diario).")
    ap.add_argument("--rodar-agora", action="store_true", help="faz um ciclo ja, assim que estiver logado")
    ap.add_argument("--testar-clique", action="store_true", help="confere o clique de vigia uma vez e sai")
    ap.add_argument("--diagnostico", action="store_true", help="lista as abas do Chrome dedicado e o estado; nao mexe em nada")
    ap.add_argument("--hora", default=None, help="HH:MM do ciclo diario (padrao: HORA_DIARIA ou 20:00)")
    a = ap.parse_args(argv)

    if a.testar_clique:
        return testar_clique()
    if a.diagnostico:
        return diagnostico()

    trava = trava_instancia_unica()  # noqa: F841 -- manter viva ate o processo sair
    hora = parse_hora(a.hora or cfg("HORA_DIARIA", "20:00"))
    keepalive_s = max(1, int(float(cfg("KEEPALIVE_MIN", "10")) * 60))
    estado = ler_estado(dt.datetime.now(), hora)
    salvar_estado(estado)
    forcar = a.rodar_agora

    manter_acordado()
    log(f"servico no ar. Ciclo diario as {hora:%H:%M}; clique de vigia a cada {keepalive_s // 60} min; "
        f"Chrome dedicado na porta {cofre.PORTA}.")
    if avisar_se_chave_errada(estado) is True:
        log("chave do Farol OK (o envio vai passar).")

    pw = None
    context = None
    ultimo_clique = 0.0
    while True:
        try:
            if context is None:
                if pw is not None:
                    try:
                        pw.stop()
                    except Exception:
                        pass  # conexao ja quebrada: o que importa e abrir uma nova
                pw = sync_playwright().start()
                _, context = cofre.conectar(pw)
                log("conectado ao Chrome dedicado.")
                ultimo_clique = 0.0
            vigia = cofre.aba_vigia(context)

            # 1. vigia: logado -> clique periodico; deslogado -> so olha, sem mexer na pagina
            #    (recarregar atrapalharia quem esta digitando senha ou aprovando o 2FA)
            logado = estado.get("logado") is True
            intervalo = keepalive_s if logado else CHECA_LOGIN_DESLOGADO_S
            if time.time() - ultimo_clique >= intervalo:
                ultimo_clique = time.time()
                ok = cofre.clique_de_vigia(vigia) if logado else cofre.esta_logado(vigia)
                if ok != estado.get("logado") or not ok:
                    registrar_login(estado, ok)

            # 2. ciclo
            if estado.get("logado"):
                agora = dt.datetime.now()
                if forcar:
                    forcar = False
                    rodar_ciclo(context, estado, agora.date().isoformat())
                    ultimo_clique = time.time()
                elif ciclo_devido(agora, estado, hora):
                    rodar_ciclo(context, estado, referencia(agora, hora).isoformat())
                    ultimo_clique = time.time()

            # 3. acompanhar a carga no Farol
            conferir_carga_pendente(estado)
        except KeyboardInterrupt:
            log("encerrando (o Chrome dedicado e o login continuam abertos).")
            return 0
        except cofre.ChromeNaoEncontrado as e:
            log(f"ERRO FATAL: {e}")
            return 3
        except Exception as e:
            log(f"erro no laco: {type(e).__name__}: {e} -- reconecto em 30s")
            context = None
            time.sleep(30)
        # Esperar PELO Playwright, nao com time.sleep: so assim os eventos do navegador
        # (abas novas, navegacao feita a mao no login) continuam sendo processados.
        try:
            if context is not None and context.pages:
                context.pages[0].wait_for_timeout(5_000)
            else:
                time.sleep(5)
        except Exception:
            time.sleep(5)


if __name__ == "__main__":
    sys.exit(main())
