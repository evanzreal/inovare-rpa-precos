"""
Cofre de login: um Chrome SO da Localiza, que fica aberto e logado.

A ideia: quem guarda o login e o Chrome, nao o processo Python. O Chrome sobe
separado (sessao propria, perfil proprio, porta de depuracao propria) e continua
vivo mesmo que o Python reinicie, caia ou seja atualizado. O Python so "visita" esse
Chrome por CDP (connect_over_cdp): abre a propria aba, trabalha, fecha SO a aba.

    Chrome dedicado (login vive aqui)  <--CDP-->  servico_localiza.py (vai e vem)

- 1 conta = 1 Chrome = 1 perfil (.perfil_localiza) = 1 porta (9301). Outra plataforma
  (Movida, B2E...) ganharia o seu proprio cofre com outra porta e outro perfil, sem
  encostar neste: COFRE_PORTA / COFRE_PERFIL.
- A porta de depuracao fica so em 127.0.0.1 (comportamento padrao do Chrome). Quem
  fala com ela controla o navegador logado: nunca expor essa porta na rede.
- Chrome 136+ so abre a porta de depuracao com --user-data-dir proprio (o perfil
  padrao e bloqueado de proposito). Este modulo sempre usa um perfil dedicado.
- Cookie de sessao so sobrevive enquanto o Chrome estiver aberto: fechar o Chrome,
  reiniciar o PC ou deixar o computador dormir = logar de novo.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from navegador import RAIZ
from precificacao.localiza.caminho import PORTAL, _logado

HOST = "127.0.0.1"
PORTA = int(os.environ.get("COFRE_PORTA", "9301"))
PERFIL = RAIZ / os.environ.get("COFRE_PERFIL", ".perfil_localiza")


class ChromeNaoEncontrado(RuntimeError):
    pass


def _candidatos_chrome() -> list[str]:
    if os.environ.get("CHROME_PATH"):
        return [os.environ["CHROME_PATH"]]
    if sys.platform == "darwin":
        return ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
                str(Path.home() / "Applications/Google Chrome.app/Contents/MacOS/Google Chrome")]
    if sys.platform == "win32":
        bases = [os.environ.get(v, "") for v in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA")]
        return [str(Path(b) / "Google/Chrome/Application/chrome.exe") for b in bases if b]
    return ["/usr/bin/google-chrome", "/usr/bin/google-chrome-stable", "/usr/bin/chromium", "/usr/bin/chromium-browser"]


def achar_chrome() -> str:
    for c in _candidatos_chrome():
        if Path(c).exists():
            return c
    raise ChromeNaoEncontrado(
        "Google Chrome nao encontrado. Instale o Chrome ou aponte CHROME_PATH para o executavel.")


def chrome_no_ar(porta: int = PORTA) -> bool:
    """O Chrome dedicado esta respondendo na porta de depuracao?"""
    try:
        with urllib.request.urlopen(f"http://{HOST}:{porta}/json/version", timeout=2) as r:
            return r.status == 200
    except Exception:
        return False


def abrir_chrome(url_inicial: str = PORTAL, porta: int = PORTA, perfil: Path = PERFIL) -> None:
    """
    Sobe o Chrome dedicado, DESACOPLADO deste processo (sessao propria): se o Python
    morrer ou for reiniciado, o Chrome -- e o login -- continuam. Janela visivel,
    porque o login (usuario, senha e aprovacao no celular) e feito nela, a mao.
    """
    perfil.mkdir(parents=True, exist_ok=True)
    args = [
        achar_chrome(),
        f"--user-data-dir={perfil}",
        f"--remote-debugging-port={porta}",
        "--no-first-run", "--no-default-browser-check",
        "--lang=pt-BR", "--accept-lang=pt-BR",
        "--window-size=1440,900", "--window-position=0,0",   # janela grande: o portal esconde menu em tela pequena
        "--password-store=basic",
        # aba em segundo plano nao pode ser "adormecida": o clique de vigia e o robo dependem disso
        "--disable-background-timer-throttling",
        "--disable-renderer-backgrounding",
        "--disable-backgrounding-occluded-windows",
        url_inicial,
    ]
    if os.environ.get("COFRE_HEADLESS"):  # so para testes automatizados; em producao o login e feito na janela
        args.insert(1, "--headless=new")
    kwargs: dict = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, "stdin": subprocess.DEVNULL,
                    "env": {**os.environ, "TZ": "America/Sao_Paulo"}}
    if sys.platform == "win32":
        kwargs["creationflags"] = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    else:
        kwargs["start_new_session"] = True  # fora do grupo de processos do Python (e do launchd)
    subprocess.Popen(args, **kwargs)

    limite = time.time() + 30
    while time.time() < limite:
        if chrome_no_ar(porta):
            return
        time.sleep(0.5)
    raise RuntimeError(f"Chrome abriu mas a porta {porta} nao respondeu em 30s")


def conectar(playwright, url_inicial: str = PORTAL):
    """
    Garante que o Chrome dedicado esta no ar (sobe se nao estiver) e conecta nele.
    Devolve (browser, context). NUNCA chame browser.close()/context.close() no
    cofre: isso e o que derrubaria o login. Para largar a conexao, playwright.stop().
    """
    if not chrome_no_ar():
        abrir_chrome(url_inicial)
    browser = playwright.chromium.connect_over_cdp(f"http://{HOST}:{PORTA}")
    context = browser.contexts[0]  # o contexto padrao e o que carrega os cookies do login
    return browser, context


def aba_vigia(context, url_inicial: str = PORTAL):
    """
    A aba que fica parada no portal e faz o clique periodico: a primeira aba que JA
    esta na home logada (checagem passiva, sem recarregar nada). Se nenhuma estiver,
    a primeira aba do Chrome. Olhar so a primeira aba nao basta (confirmado
    2026-12-06): o login pode terminar em outra aba, e a ordem das abas muda entre
    conexoes -- o servico ficava "deslogado" com o Chrome logado.
    Nunca abre aba nova se ja existe alguma: durante o login isso atrapalharia.
    """
    for page in context.pages:
        if esta_logado(page):
            return page
    if context.pages:
        return context.pages[0]
    page = context.new_page()
    page.goto(url_inicial)
    return page


def descrever_abas(context) -> list[str]:
    """Para diagnostico: cada aba, se esta logada, e a URL SEM query (pode ter token de sessao)."""
    linhas = []
    for i, page in enumerate(context.pages):
        try:
            url = page.url.split("?", 1)[0].split("#", 1)[0]
        except Exception:
            url = "?"
        linhas.append(f"aba {i}: {'LOGADA' if esta_logado(page) else 'nao logada'}  {url}")
    return linhas or ["(nenhuma aba aberta)"]


def esta_logado(page) -> bool:
    """
    Checagem passiva (nao navega, nao clica): seguro de rodar enquanto alguem loga.

    O page.title() antes NAO e enfeite. No sync API do Playwright os eventos do
    navegador (ex.: "a aba navegou para outra URL") so sao processados quando o Python
    faz alguma chamada ao Playwright; time.sleep nao processa nada e page.url devolve o
    ultimo valor JA processado. Sem uma chamada de verdade, um servico conectado desde
    a tela de login via page.url congelada em /login para sempre -- e _logado() sai
    pelo "/login" sem chamar nada (confirmado no 1o uso real, 2026-12-06: Chrome
    logado, servico "deslogado"). title() e uma ida-e-volta que despacha os eventos
    pendentes antes de lermos a URL.
    """
    try:
        page.title()
        return _logado(page)
    except Exception:
        return False


def clique_de_vigia(page, url: str = PORTAL, esperar_s: int = 30) -> bool:
    """
    Mantem a sessao viva: recarrega o portal (isso e uma requisicao ao servidor, que
    renova o prazo de inatividade -- clique so no navegador nao renovaria) e faz um
    clique REAL na caixa de busca do cabecalho, que so existe logado. A caixa de busca
    so ganha foco: nao dispara nada. Devolve False se nao estiver logado -- ou seja, e
    tambem a checagem de que o login continua de pe.

    So chame quando se espera estar logado: o goto() atrapalharia quem estiver
    digitando senha ou aprovando o 2FA. Estando deslogado, use esta_logado().
    """
    page.goto(url, wait_until="domcontentloaded")
    limite = time.time() + esperar_s
    while time.time() < limite:
        if _logado(page):
            caixa = page.get_by_placeholder("Search...").first
            caixa.click()
            page.wait_for_timeout(400)
            page.keyboard.press("Escape")
            return True
        page.wait_for_timeout(1_000)
    return False
