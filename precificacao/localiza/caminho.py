"""
Localiza · precificacao.

Da reuniao original: existe um Excel completo pra baixar (todas as combinacoes:
km, prazo, preco), mas pede 2FA a cada 15 dias e SO O SOCIO tem o autenticador
-> precisa coordenar login nesses momentos. NAO EXPLORAMOS essa rota ainda.

Rota (confirmada manualmente em 2026-09-13, automatizada aqui):

    MENU > Oportunidade > (visao "Oportunidades abertas" -- a visao "Todas"
    trava carregando pra sempre, ver nota abaixo) > abrir uma oportunidade
    qualquer > botao "Nova Proposta" (canto superior direito).

Formulario "Proposta Meoo" (Salesforce LWC). Campos fixos pra TODA consulta:
    - Tipo da proposta: "Normal"
    - Categoria: "Todas" (nao filtrar por categoria)
    - Desconto (%): sempre "13" (o campo converte pra "13,00") -- a
      Localiza carrega um valor default sozinha (ex.: "12,00") de forma
      ASSINCRONA, a qualquer momento depois que o modal abre. Setar so uma
      vez no inicio nao e confiavel -- setar de novo a cada combinacao, bem
      antes de cada "Calcular". Usar .fill() (limpa e substitui via DOM),
      NUNCA Ctrl/Cmd+A (confirmado que nao seleciona nada nesse campo).

DESCOBERTA DINAMICA em vez de listas fixas (2026-09-14) -- Modelo, Prazo e
Franquia mudam ao longo do tempo (novo modelo no catalogo, novo prazo
oferecido, teto de franquia mudando por prazo), entao em vez de assumir
valores hardcoded o robo LE do HTML o que existe a cada rodada:
    - Catalogo de Modelo: clicar no campo Modelo VAZIO (sem digitar nada)
      lista o catalogo inteiro (confirmado: 219 modelos, todos simultaneos
      no DOM, sem paginacao -- ver _descobrir_catalogo_modelos).
    - Prazo: abrir o combobox e ler todas as opcoes role=option visiveis
      (ver _ler_opcoes_combobox).
    - Franquia: MESMA funcao, mas reaberta a CADA Prazo -- confirmado que o
      conjunto de franquias oferecidas realmente muda com o Prazo (regra de
      negocio real: prazos mais longos tem teto de franquia mais baixo, ex.
      36 meses so oferece até 3000 KM pra alguns modelos -- bateu exatamente
      com os buracos da amostra manual 2026-09-13). Como agora tentamos
      exatamente o que foi descoberto, nunca tentamos uma franquia que nao
      existe -- sem necessidade de tratar "opcao ausente" como caso especial.

MAQUINA DE ESTADOS -- o catalogo tem ~219 modelos x ate 45 combinacoes cada,
um job de varias horas que vai, em algum momento, bater num timeout de login
ou outro problema pontual. Por isso o progresso e persistido em
saidas/plano_localiza.csv (modelo,status,tentativas -- status: pendente|
concluido|erro|falhou) e saidas/resultado_localiza.csv (linhas ja
confirmadas). A cada execucao: descobre o catalogo atual, adiciona ao plano
qualquer modelo novo (nunca sobrescreve status de modelo ja existente), e
processa em loop o proximo modelo pendente/erro ate nao sobrar nenhum.
Cada modelo e processado com as linhas em MEMORIA (buffer) -- so grava no
resultado.csv e marca "concluido" se o sweep inteiro (Pintura -> todos os
Prazos -> todas as Franquias de cada Prazo) terminar sem excecao. Se der
erro no meio, o modelo vira "erro" (ou "falhou" apos MAX_TENTATIVAS) e sera
refeito do ZERO na proxima tentativa -- nunca fica meio gravado, nunca
duplica. Um crash do processo inteiro no meio de um modelo simplesmente
deixa esse modelo com o status de ANTES da tentativa atual (o plano so e
atualizado nos checkpoints, apos cada modelo terminar) -- ele e retentado
na proxima execucao, sem estado inconsistente possivel.

Pra comecar um ciclo NOVO (ex.: proximo mes), apague ou renomeie
saidas/plano_localiza.csv e saidas/resultado_localiza.csv -- o robo sempre
resume o que encontrar, nunca decide sozinho quando "zerar".

Pintura depende do que o modelo escolhido tem disponivel -- ordem de prioridade:
    1. "Solida"
    2. se nao tiver Solida, "Metalica"
    3. se nao tiver Metalica, "Perolizada"

Login feito pelo Guilherme em 2026-06-26.
Portal (Salesforce Experience Cloud): https://localiza.my.site.com/meoorevendas/s/

Amostra manual de referencia: amostra_2026-09-13.csv nesta pasta (modelo
TERA 12V FLEX 1.0, Suv, Solida, desconto 13%). Rodada real completa em
2026-09-14 confirmou bater exatamente com ela (incluindo as celulas que a
amostra deixou em branco -- regra de negocio real, nao limitacao de teste).

VALIDACAO PONTA A PONTA -- gotchas de seletor confirmados via HTML real
(incluindo shadow DOM), inspecionado manualmente no navegador antes de
escrever cada trecho de codigo:

 1. page.goto(PORTAL) -- se a sessao ja estiver valida, cai direto na home;
    senao mostra login (as vezes com verificacao Toopher/2FA).
 2. Esperar logado: NAO usar o texto "MENU" pra checar (existe um item de
    nav escondido com o mesmo texto). Usar URL fora de /login,/identity/,
    /secur/ + a caixa "Search..." do header global.
 3. Clicar "Menu" (texto real no HTML e "Menu", so aparece MAIUSCULO por
    CSS text-transform -- por isso match exato quebra, usar substring).
 4. Clicar "Oportunidade" (mesmo caso: texto real e "Oportunidade", nao
    "OPORTUNIDADE" -- NUNCA usar exact=True nesses itens do nav).
 5. Trocar a visualizacao de "Todas" (trava carregando pra sempre) pra
    "Oportunidades abertas": clicar no botao "Todas", digitar no campo
    "Pesquisar listas...", clicar na opcao. Texto "Oportunidades abertas"
    esse sim e exato (nao passa por text-transform).
 6. Abrir uma oportunidade ABERTA da lista (link com href contendo
    "/opportunity/"). IMPORTANTE: oportunidades em fase final (ex.: visao
    "Ganhos") mostram o aviso "Fase invalida! Nao e possivel gerar
    propostas para oportunidades ja finalizadas" e o formulario fica
    inutil -- por isso o passo 5 (forcar "Oportunidades abertas") importa.
 7. Clicar "Nova Proposta" (texto exato, sem pegadinha de maiuscula).
 8. Preencher "Tipo da proposta" = "Normal" -- PRECISA ser o primeiro campo.
    O combobox "Modelo" fica com disabled=true (confirmado via HTML) at
    Tipo da proposta ser escolhido; so depois disso o Modelo vira um campo
    de busca de verdade.
 9. Categoria = "Todas" (label + role=option, sem pegadinha).
10. Modelo: NAO e um lightning-base-combobox como os outros -- e um lookup
    (c-combobox) de busca real. O campo vira um <input placeholder=
    "Selecione um modelo..."> de verdade (sem aria-label). A lista de
    sugestoes (com busca OU vazia -- ver _descobrir_catalogo_modelos) usa
    <ul role="presentation"><li class="each-item"> puro, SEM role="option"
    em lugar nenhum -- NUNCA usar get_by_role pra essas opcoes, so texto.
11. Pintura: pra ABRIR o combobox, get_by_label NUNCA funciona -- e um
    lightning-combobox com variant="label-hidden" (o <label><span>Pintura
    </span></label> e o <div role="combobox"> sao filhos irmaos do mesmo
    container-pai, sem aria-label/aria-labelledby/for ligando os dois).
    Usar _combobox_por_label_proxima(). Ja as OPCOES (ex. "PINTURA SOLIDA")
    sao <span> sem role, mas o ANCESTRAL <lightning-base-combobox-item> tem
    role="option" -- get_by_role("option") funciona normal pra elas (e pras
    de Prazo/Franquia tambem).
12. "Pacotes Fabrica": MESMO padrao label-hidden da Pintura. Pra ALGUNS
    modelos (confirmado: COMPASS LONGITUDE, que tem opcao real de teto
    solar) esse campo e OBRIGATORIO -- sem escolher nada, o wizard trava
    no estagio "Pacote Fabrica" (ver a barra de progresso textual da
    pagina: "Inicio/Modelo/Pintura/Pacote Fabrica/Calculo") e "Calcular"
    fica disabled=true pra sempre (nao e timeout de espera, e requisito
    real faltando). Pra a maioria dos modelos esse campo nao tem opcoes e
    nao bloqueia nada -- mas sempre abrir e checar, escolhendo "PADRAO
    (FABRICA)" quando existir (prioridade), ou a primeira opcao, ou so
    fechar se nao tiver nenhuma. A lista pode trazer opcoes REPETIDAS
    (NOVO KICKS SENSE: 3x "PADRAO (FABRICA)") -- clicar sempre com .first.
    Se so ha UMA opcao, o campo ja vem preenchido e desabilitado.
    Pintura tem o mesmo cuidado: varias variantes ("SOLIDA", "SOLIDA - II",
    "SOLIDA BRANCO", "- BICOLOR") -- _escolher_pintura() prefere a base.
13. Prazo e Franquia: descobertos ao vivo (ver acima), depois selecionados
    com o texto EXATO lido do DOM (_abrir_combobox_e_escolher(...,
    exato=True) -- sem adivinhar formatacao/capitalizacao).
14. Desconto (%) = "13" (fill + blur) -- de novo a cada combinacao, ver
    nota acima sobre o default assincrono.
15. Clicar "Calcular" e esperar "Valor PMT Final" mudar de valor (NAO
    recalcula sozinho ao trocar prazo/franquia). Modelos caros (XC60) podem
    demorar >8s: PMT zerado -> re-clica Calcular (ate 3x, esperas
    crescentes); persistindo, levanta erro em vez de gravar zero.
16. Ler "Valor PMT Final" e "Km Excedente".
"""

from __future__ import annotations

import csv
import datetime
import re

from playwright.sync_api import Page, expect
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

from modelos import LinhaPreco
from navegador import RAIZ

PORTAL = "https://localiza.my.site.com/meoorevendas/s/"
SAIDA_DIR = RAIZ / "saidas"
CAMINHO_PLANO = SAIDA_DIR / "plano_localiza.csv"
CAMINHO_RESULTADO = SAIDA_DIR / "resultado_localiza.csv"

PINTURAS_PRIORIDADE = ["solida", "metalica", "perolizada"]
MAX_TENTATIVAS = 3
MAX_OPORTUNIDADES_TENTADAS = 10
# Quantos modelos SEGUIDOS podem chegar em "falhou" antes de abortar a rodada.
# Sem isso, uma sessao que caiu no meio gastaria horas "falhando" o catalogo
# inteiro. Abortar preserva o plano: a proxima rodada retoma de onde parou.
MAX_MODELOS_FALHOS_SEGUIDOS = 4


class SessaoExpirada(RuntimeError):
    """O portal pediu login de novo. Quem chama (servico) avisa e espera o login."""

# [debug] corta a lista descoberta pra testar o ciclo completo (descoberta ->
# plano -> processar -> csv -> resume) rapido, sem esperar pelos ~219 modelos
# do catalogo inteiro. Confirmado 2026-09-14: ciclo completo + resume
# validados com 3 modelos. None = catalogo inteiro.
LIMITE_MODELOS_DEBUG: int | None = None


def _sem_acento(s: str) -> str:
    troca = str.maketrans("áàâãéêíóôõúüçÁÀÂÃÉÊÍÓÔÕÚÜÇ", "aaaaeeiooouucAAAAEEIOOOUUC")
    return s.translate(troca)


def _escolher_pintura(opcoes: list[str]) -> str | None:
    """
    Prioridade Solida > Metalica > Perolizada. Dentro do tipo, prefere a
    variante base: sem "BICOLOR" e sem sufixo " - II"/" - III" (confirmado
    2026-10-04, PULSE AUDACE: a lista traz "SOLIDA - BICOLOR" ANTES de "SOLIDA",
    entao pegar a primeira que contem "solida" escolhia a bicolor). Empate
    -> a primeira na ordem da lista.
    """
    for prioridade in PINTURAS_PRIORIDADE:
        candidatas = [
            (i, txt) for i, txt in enumerate(opcoes)
            if prioridade in _sem_acento(txt).lower()
        ]
        if candidatas:
            def chave(c: tuple[int, str]):
                low = _sem_acento(c[1]).lower()
                return ("bicolor" in low, " - " in low, c[0])
            return min(candidatas, key=chave)[1]
    return opcoes[0] if opcoes else None


def _parse_moeda(texto: str | None) -> float | None:
    """'R$ 2.916,00' -> 2916.00"""
    if not texto:
        return None
    limpo = texto.replace("R$", "").strip().replace(".", "").replace(",", ".")
    try:
        return float(limpo)
    except ValueError:
        return None


def _extrair_numero(texto: str) -> int:
    """'36 meses' -> 36, '3500 KM' -> 3500."""
    m = re.search(r"\d+", texto)
    return int(m.group()) if m else 0


def _logado(page: Page) -> bool:
    """
    True se a pagina atual e a home logada. Nao usa o texto "MENU" pra
    detectar (ha um item de nav escondido -- provavelmente versao mobile --
    com o mesmo texto, e o .first pegava esse em vez do visivel). Em vez
    disso: URL fora de login/identity/secur + a caixa de busca "Search..."
    do header global, que so existe logado.
    """
    url = page.url
    if any(trecho in url for trecho in ("/login", "/identity/", "/secur/")):
        return False
    return page.get_by_placeholder("Search...").count() > 0


def _sessao_caiu(page: Page) -> bool:
    """Checagem barata (so a URL, sem tocar na pagina): o portal mandou pro login?"""
    try:
        return any(trecho in page.url for trecho in ("/login", "/identity/", "/secur/"))
    except Exception:
        return False


def _esperar_logado(page: Page, timeout_ms: int = 600_000):
    """
    Espera o login terminar (ver _logado). Salesforce as vezes mostra um
    dialogo de erro ("Sorry to interrupt" / "CSS Error") que trava o
    carregamento do resto da pagina ate clicar "Refresh" -- se aparecer,
    clica sozinho e continua esperando.
    """
    refresh = page.get_by_role("button", name="Refresh")
    decorrido = 0
    passo = 2_000
    while decorrido < timeout_ms:
        if _logado(page):
            return
        if refresh.count() and refresh.first.is_visible():
            print("   [localiza] dialogo 'Sorry to interrupt / CSS Error' apareceu -- clicando Refresh", flush=True)
            refresh.first.click()
            page.wait_for_timeout(3_000)
            decorrido += 3_000
            continue
        page.wait_for_timeout(passo)
        decorrido += passo
    page.screenshot(path="_debug_timeout_login.png")
    raise TimeoutError(
        f"Login nao concluido a tempo (url final: {page.url}) -- "
        "screenshot salvo em _debug_timeout_login.png"
    )


def _clicar_visivel(locator):
    """
    Clica no primeiro elemento VISIVEL entre os que o locator encontrou.
    Precisa disso porque a pagina as vezes tem um item de nav escondido
    (ex.: versao mobile) com o mesmo texto do visivel, e locator.first
    pegaria o escondido (nunca fica clicavel -> timeout).
    """
    for el in locator.all():
        if el.is_visible():
            el.click()
            return
    locator.first.click()  # nenhum visivel -- deixa o erro do Playwright explicar


def _definir_desconto(page: Page, valor: str = "13"):
    """
    Define "Desconto (%)". Confirmado via HTML real (inspecionando o
    <input inputmode="decimal"> por tras do <lightning-input>): o campo
    pode ter um valor default carregado de forma ASSINCRONA pela Localiza
    (ex.: "12,00", visto aparecer sozinho ja no primeiro load do modal,
    antes de qualquer campo ser tocado) -- por isso chamar isto so uma vez
    no inicio corre risco de ser sobrescrito depois. Ctrl/Cmd+A pra
    selecionar tudo NAO funciona nesse campo (testado: selectionStart ==
    selectionEnd apos o atalho, ou seja, nao seleciona nada) -- por isso
    usar .fill() (que limpa e substitui via DOM diretamente, testado e
    confirmado que fica exatamente "13,00", sem concatenar) em vez de
    Ctrl+A+Delete+digitar. Chamar isto de novo antes de CADA "Calcular".
    """
    campo = page.get_by_label("Desconto (%)").first
    esperado = float(valor)
    for _ in range(3):
        campo.fill(valor)
        campo.blur()
        atual = _parse_moeda(campo.input_value())
        if atual == esperado:
            return
    raise ValueError(
        f"Nao consegui definir Desconto = {valor} "
        f"(valor final no campo: {campo.input_value()!r})"
    )


def _combobox_por_label_proxima(page: Page, label_texto: str):
    """
    Alguns combobox (confirmado: "Pintura") usam lightning-combobox com
    variant="label-hidden" -- o <label> visivel NAO tem associacao
    aria/for com o controle (confirmado via HTML: <label><span>Pintura
    </span></label> e o <div role="combobox"> sao filhos irmaos do mesmo
    container-pai, sem aria-label/aria-labelledby/for nenhum ligando os
    dois). get_by_label nunca acha isso. Em vez disso: acha o <label>
    pelo texto e desce pro role=combobox dentro do container-irmao.
    """
    label = page.locator("label", has_text=label_texto).first
    return label.locator(
        "xpath=../following-sibling::div[contains(@class,'slds-combobox_container')]//div[@role='combobox']"
    ).first


def _abrir_combobox_e_escolher(
    page: Page, label: str, valor: str, *, exato: bool = True, timeout_ms: int = 30_000
):
    """
    Abre um combobox lightning pelo label visivel e clica na opcao pelo texto.
    Usa scroll_into_view_if_needed() (nao mouse.wheel(), que rola o que
    estiver debaixo da posicao ATUAL do mouse -- depois de abrir o combobox
    isso fica sobre o botao do campo, nao necessariamente sobre o dropdown)
    pra garantir que a opcao fique visivel se ela existir mas estiver fora
    da area visivel no momento.
    """
    # .first: o dropdown fechado tambem tem o mesmo aria-label do botao
    # (confirmado via erro real do Playwright -- strict mode violation),
    # o botao vem primeiro no DOM.
    page.get_by_label(label, exact=False).first.click()
    opcao = page.get_by_role("option", name=valor, exact=exato)
    for _ in range(20):
        if opcao.count():
            try:
                opcao.first.scroll_into_view_if_needed(timeout=1_000)
            except PlaywrightTimeoutError:
                pass
            if opcao.first.is_visible():
                break
        page.wait_for_timeout(120)
    opcao.first.click(timeout=timeout_ms)


def _indices_oportunidades_validas(page: Page) -> list[int]:
    """
    Indices (0-based, na ordem da lista) das linhas de "Oportunidades abertas"
    cuja "Data de fechamento" e >= hoje. Confirmado 2026-10-26: oportunidade
    com data de fechamento VENCIDA mostra o aviso "Data de fechamento
    invalida!" e o combobox Categoria fica sem nenhuma opcao (nem "Todas") --
    o robo travava 30s e morria. A lista esta ordenada por razao social, entao
    a "primeira" oportunidade pode estar vencida; aqui filtramos pela coluna.
    Se nao conseguir ler a coluna/datas, devolve todas as linhas (a checagem
    real continua sendo tentar abrir a Categoria -- ver _abrir_formulario_proposta).
    """
    cabecalhos = page.locator("table thead th").all_inner_texts()
    col = next((i for i, h in enumerate(cabecalhos) if "Data de fechamento" in h), None)
    linhas = page.locator("table tbody tr")
    n = linhas.count()
    if col is None:
        return list(range(n))
    hoje = datetime.date.today()
    validas = []
    for i in range(n):
        celulas = linhas.nth(i).locator("th, td").all_inner_texts()
        m = re.search(r"(\d{2})/(\d{2})/(\d{4})", celulas[col]) if col < len(celulas) else None
        if m is None:
            continue
        dia, mes, ano = (int(x) for x in m.groups())
        if datetime.date(ano, mes, dia) >= hoje:
            validas.append(i)
    return validas or list(range(n))


def _abrir_formulario_proposta(page: Page, url_lista: str):
    """
    Abre uma oportunidade aberta de data valida -> "Nova Proposta" -> Tipo da
    proposta = Normal -> Categoria = Todas. Se a Categoria nao oferecer
    "Todas" em ate 10s (oportunidade vencida/inutil), volta pra lista e tenta
    a proxima candidata (max MAX_OPORTUNIDADES_TENTADAS).
    """
    candidatas = _indices_oportunidades_validas(page)[:MAX_OPORTUNIDADES_TENTADAS]
    for tentativa, idx in enumerate(candidatas):
        if tentativa > 0:
            page.goto(url_lista)
            page.wait_for_selector("table", timeout=20_000)
        try:
            linha = page.locator("table tbody tr").nth(idx)
            linha.locator("a[href*='/opportunity/']").first.click()
            page.get_by_role("button", name="Nova Proposta").click()
            print(f"   [localiza] formulario Nova Proposta aberto (oportunidade #{idx + 1} da lista), "
                  "preenchendo campos fixos...", flush=True)
            _abrir_combobox_e_escolher(page, "Tipo da proposta", "Normal")
            _abrir_combobox_e_escolher(page, "Categoria", "Todas", timeout_ms=10_000)
            return
        except PlaywrightTimeoutError:
            print(f"   [localiza] oportunidade #{idx + 1} nao liberou a Categoria "
                  "(data vencida?) -- tentando a proxima", flush=True)
    raise RuntimeError(
        f"Nenhuma das {len(candidatas)} primeiras oportunidades abertas liberou o formulario de proposta"
    )


def _ler_opcoes_combobox(page: Page, label: str) -> list[str]:
    """
    Abre o combobox pelo label e le os textos de TODAS as opcoes atualmente
    oferecidas (role=option, visiveis), na ordem em que aparecem, sem
    assumir uma lista fixa -- se a Localiza mudar o que esta disponivel
    (novo Prazo, teto de Franquia diferente), o robo se adapta sozinho.
    Rola a ultima opcao conhecida pra dentro da view a cada rodada (util
    se um dia a lista virar virtualizada de verdade -- hoje sai do loop
    cedo, sem custo, porque tudo ja vem no DOM de uma vez). Fecha com
    Escape sem selecionar nada.
    """
    page.get_by_label(label, exact=False).first.click()
    vistos: dict[str, None] = {}
    rodadas_sem_novidade = 0
    for _ in range(15):
        opcoes = [el for el in page.get_by_role("option").all() if el.is_visible()]
        antes = len(vistos)
        for el in opcoes:
            texto = el.inner_text().strip()
            if texto:
                vistos[texto] = None
        if len(vistos) == antes:
            rodadas_sem_novidade += 1
            if rodadas_sem_novidade >= 2:
                break
        else:
            rodadas_sem_novidade = 0
        if opcoes:
            try:
                opcoes[-1].scroll_into_view_if_needed(timeout=500)
            except PlaywrightTimeoutError:
                pass
        page.wait_for_timeout(80)
    page.keyboard.press("Escape")
    return list(vistos.keys())


def _descobrir_catalogo_modelos(page: Page) -> list[str]:
    """
    Descobre TODOS os modelos do catalogo (Categoria=Todas) direto do HTML,
    sem lista fixa. Confirmado ao vivo (2026-09-14): so de clicar no campo
    Modelo VAZIO (sem digitar nada) a Localiza ja lista o catalogo inteiro
    (219 modelos, ordem alfabetica) inteirinho no DOM de uma vez -- SEM
    paginacao/scroll/virtualizacao (ul.scrollHeight == ul.clientHeight).
    Le todo <li class="each-item"> (mesmo formato de opcao do Modelo
    documentado no passo 10 do topo do arquivo -- sem role="option").
    """
    campo_modelo = page.get_by_placeholder("Selecione um modelo")
    if campo_modelo.count() == 0:
        campo_modelo = page.get_by_label("Modelo", exact=False)
    campo_modelo.first.click()
    page.wait_for_timeout(300)  # da tempo da lista carregar
    nomes = [n.strip() for n in page.locator("li.each-item:visible").all_inner_texts() if n.strip()]
    page.keyboard.press("Escape")
    return nomes


def _carregar_plano() -> dict[str, dict]:
    """
    "falhou" (MAX_TENTATIVAS esgotadas) e terminal DENTRO de uma execucao --
    evita loop infinito tentando pra sempre um modelo genuinamente quebrado
    na mesma rodada. Mas nao pode ser terminal PARA SEMPRE: confirmado na
    pratica (2026-09-14) que um modelo cai em "falhou" por um bug real do
    codigo (ex.: campo obrigatorio que a gente nao preenchia), corrigido
    DEPOIS que a rodada ja tinha esgotado as tentativas dele -- sem isto,
    nenhuma execucao futura tentaria de novo, mesmo com o bug corrigido.
    Por isso: toda vez que o plano e carregado (inicio de uma execucao
    NOVA), "falhou" volta a ser "pendente" com tentativas=0 -- cada
    execucao do script e uma chance nova.
    """
    if not CAMINHO_PLANO.exists():
        return {}
    with open(CAMINHO_PLANO, newline="", encoding="utf-8") as f:
        plano = {
            linha["modelo"]: {"status": linha["status"], "tentativas": int(linha["tentativas"])}
            for linha in csv.DictReader(f)
        }
    for info in plano.values():
        if info["status"] == "falhou":
            info["status"] = "pendente"
            info["tentativas"] = 0
    return plano


def _salvar_plano(plano: dict[str, dict]):
    with open(CAMINHO_PLANO, "w", newline="", encoding="utf-8") as f:
        escritor = csv.writer(f)
        escritor.writerow(["modelo", "status", "tentativas"])
        for modelo, info in plano.items():
            escritor.writerow([modelo, info["status"], info["tentativas"]])


def _atualizar_catalogo(plano: dict[str, dict], modelos: list[str]) -> dict[str, dict]:
    """Adiciona como 'pendente' qualquer modelo novo; nunca sobrescreve status existente."""
    for modelo in modelos:
        if modelo not in plano:
            plano[modelo] = {"status": "pendente", "tentativas": 0}
    return plano


def _proximo_modelo(plano: dict[str, dict]) -> str | None:
    for modelo, info in plano.items():
        if info["status"] in ("pendente", "erro"):
            return modelo
    return None


def _gravar_resultado(linhas: list[LinhaPreco]):
    """Append no CSV final consolidado -- so chamado quando um modelo termina com sucesso."""
    novo = not CAMINHO_RESULTADO.exists()
    with open(CAMINHO_RESULTADO, "a", newline="", encoding="utf-8") as f:
        escritor = csv.writer(f)
        if novo:
            escritor.writerow([
                "locadora", "modelo", "pintura", "pessoa",
                "prazo_meses", "franquia_km", "pmt_final", "km_excedente",
            ])
        for linha in linhas:
            escritor.writerow([
                linha.locadora, linha.modelo, linha.bruto.get("pintura"), linha.pessoa,
                linha.meses, linha.km_mes, linha.preco, linha.bruto.get("km_excedente"),
            ])


def _processar_modelo(page: Page, modelo: str) -> list[LinhaPreco]:
    """
    Faz o sweep completo de UM modelo: seleciona Modelo + Pintura, descobre
    Prazo e Franquia ao vivo, e calcula todas as combinacoes. Levanta
    excecao se qualquer passo falhar -- quem chama decide o que fazer (o
    modelo so e considerado concluido se isto retornar sem erro).
    """
    # "Modelo" tem DUAS representacoes dependendo do estado (confirmado via
    # HTML real): desabilitado = <button aria-label="Modelo">; habilitado
    # (depois do Tipo da proposta) = <input placeholder="Selecione um
    # modelo..."> SEM aria-label nenhum -- get_by_label nao acha nada nesse
    # estado. Tenta o placeholder primeiro (e o estado esperado aqui), cai
    # pro label se nao achar.
    campo_modelo = page.get_by_placeholder("Selecione um modelo")
    if campo_modelo.count() == 0:
        campo_modelo = page.get_by_label("Modelo", exact=False)
    opcao_modelo = page.get_by_text(modelo, exact=False)
    for _tentativa in range(3):
        campo_modelo.first.click()
        page.keyboard.press("ControlOrMeta+A")
        page.keyboard.press("Delete")
        page.keyboard.type(modelo)
        try:
            opcao_modelo.first.wait_for(state="visible", timeout=10_000)
            break
        except PlaywrightTimeoutError:
            continue
    else:
        raise TimeoutError(f"Opcao do modelo '{modelo}' nao apareceu apos 3 tentativas")
    opcao_modelo.first.click()

    # pintura: prioridade Solida > Metalica > Perolizada, conforme o que
    # estiver disponivel pra ESTE modelo
    _combobox_por_label_proxima(page, "Pintura").click()
    # so as opcoes VISIVEIS agora -- outros comboboxes fechados podem
    # deixar role="option" escondidos no DOM que poluiriam a lista
    opcoes_pintura = [el.inner_text() for el in page.get_by_role("option").all() if el.is_visible()]
    pintura_escolhida = _escolher_pintura(opcoes_pintura)
    if pintura_escolhida:
        # .first: o texto pode se repetir na lista -- sem isso o Playwright
        # levanta "strict mode violation" quando acha mais de um
        page.get_by_role("option", name=pintura_escolhida, exact=True).first.click()
    else:
        page.keyboard.press("Escape")

    # "Pacotes Fabrica": confirmado ao vivo (2026-09-14, modelo COMPASS
    # LONGITUDE) -- pra ALGUNS modelos esse campo tem opcoes reais (ex.:
    # pacote de teto solar) e e OBRIGATORIO: sem escolher nada aqui o
    # wizard trava no estagio "Pacote Fabrica" e o botao "Calcular" fica
    # disabled=true pra sempre (30s timeout, nao e bug de espera). Mesmo
    # padrao label-hidden da Pintura -- usa _combobox_por_label_proxima().
    # Prioridade: "PADRAO (FABRICA)" (equivalente ao Categoria=Todas, a
    # opcao sem extras); se nao tiver essa opcao especifica mas tiver
    # outras, pega a primeira; se nao tiver NENHUMA opcao (a maioria dos
    # modelos, confirmado: nao bloqueia o Calcular), so fecha.
    _combobox_por_label_proxima(page, "Pacotes Fábrica").click()
    opcoes_pacote = [el.inner_text() for el in page.get_by_role("option").all() if el.is_visible()]
    pacote_escolhido = None
    for opcao_txt in opcoes_pacote:
        if "padrao" in _sem_acento(opcao_txt).lower():
            pacote_escolhido = opcao_txt
            break
    if not pacote_escolhido and opcoes_pacote:
        pacote_escolhido = opcoes_pacote[0]
    if pacote_escolhido:
        # .first: confirmado 2026-10-04 (NOVO KICKS SENSE) -- a lista pode
        # trazer 3 opcoes IDENTICAS "PADRAO (FABRICA)"; sem .first o
        # Playwright levanta "strict mode violation" e o modelo falha 3x
        page.get_by_role("option", name=pacote_escolhido, exact=True).first.click()
    else:
        page.keyboard.press("Escape")

    linhas: list[LinhaPreco] = []
    prazos = _ler_opcoes_combobox(page, "Prazo")
    for prazo_txt in prazos:
        _abrir_combobox_e_escolher(page, "Prazo", prazo_txt, exato=True)
        prazo = _extrair_numero(prazo_txt)

        # reaberto a CADA prazo -- confirmado que o conjunto de franquias
        # oferecidas muda de acordo com o prazo selecionado
        franquias = _ler_opcoes_combobox(page, "Franquia")
        for franquia_txt in franquias:
            _abrir_combobox_e_escolher(page, "Franquia", franquia_txt, exato=True)
            franquia = _extrair_numero(franquia_txt)

            # setar de novo a cada combinacao -- confirmado que a Localiza
            # pode repopular um default sozinha em qualquer momento, entao
            # setar so uma vez no inicio nao e confiavel
            _definir_desconto(page, "13")

            # Confirmado 2026-10-04 (XC60 T8 ULTRA DARK, 12m/5000 e 36m/750):
            # o calculo de modelos caros pode demorar mais que 8s e o robo
            # gravava PMT=0 sem avisar (o preco real existia: R$ 32.802 e
            # R$ 15.145). Agora PMT zerado -> clica Calcular de novo esperando
            # mais; se persistir, levanta erro (o modelo e refeito -- nunca
            # grava zero como se fosse preco).
            campo_pmt = page.get_by_label("Valor PMT Final").first
            pmt_final = None
            for espera_ms in (8_000, 15_000, 30_000):
                anterior = campo_pmt.input_value()
                page.get_by_role("button", name="Calcular").first.click()
                try:
                    expect(campo_pmt).not_to_have_value(anterior, timeout=espera_ms)
                except AssertionError:
                    pass  # mesmo preco da combinacao anterior, ou ainda sem resposta
                pmt_final = _parse_moeda(campo_pmt.input_value())
                if pmt_final:
                    break
            if not pmt_final:
                raise RuntimeError(f"PMT zerado apos 3 tentativas de Calcular ({prazo}m/{franquia}km)")

            km_excedente_txt = page.get_by_label("Km Excedente").first.input_value()
            km_excedente = _parse_moeda(km_excedente_txt)

            linhas.append(LinhaPreco(
                locadora="localiza",
                modelo=modelo,
                pessoa="juridica",
                meses=prazo,
                km_mes=franquia,
                preco=pmt_final,
                bruto={"km_excedente": km_excedente, "pintura": pintura_escolhida},
            ))
            print(f"      [localiza] {modelo} {prazo}m/{franquia}km -> R$ {pmt_final}", flush=True)

    return linhas


class Localiza:
    nome = "localiza"
    metodo = "raspagem"  # simulacao via "Nova Proposta"; Excel com 2FA fica de reserva

    def coletar(self, context, esperar_login_s: int = 180) -> list[LinhaPreco]:
        """
        Abre UMA aba propria no 'context' recebido e fecha so ela no fim (nunca
        fecha o navegador) -- por isso serve tanto pro navegador do executar.py
        quanto pro Chrome dedicado do servico_localiza (cofre de login).

        esperar_login_s: quanto esperar o portal mostrar a home logada.
          180 (padrao) = execucao manual, da tempo de logar + verificacao 2 etapas.
          ~20 = servico: o login ja existe no Chrome dedicado; se nao estiver
          logado, levanta SessaoExpirada em vez de ficar esperando.
        """
        SAIDA_DIR.mkdir(exist_ok=True)
        page = context.new_page()
        try:
            return self._coletar_na_pagina(page, esperar_login_s)
        finally:
            try:
                page.close()
            except Exception:
                pass  # navegador ja fechou -- nada a fazer

    def _coletar_na_pagina(self, page: Page, esperar_login_s: int) -> list[LinhaPreco]:
        page.goto(PORTAL)
        # 180s (era 60s): confirmado 2026-11-09 que a verificacao em 2 etapas
        # (Toopher) pode passar de 60s e o robo morria na tela de verificacao.
        # _esperar_logado() sai assim que loga, entao esperar mais nao custa nada.
        print(f"   [localiza] aguardando login -- ate {esperar_login_s}s (inclui a verificacao em 2 etapas)...", flush=True)
        try:
            _esperar_logado(page, timeout_ms=esperar_login_s * 1000)
        except TimeoutError as e:
            raise SessaoExpirada(str(e)) from e
        print("   [localiza] logado, seguindo com o formulario...", flush=True)

        _clicar_visivel(page.get_by_text("MENU"))
        _clicar_visivel(page.get_by_text("OPORTUNIDADE"))
        print("   [localiza] abriu Oportunidade, trocando visao...", flush=True)

        # a visao "Todas" trava carregando pra sempre -- forcar "Oportunidades abertas".
        # O trigger do seletor de visualizacao NAO tem role="button" (e uma
        # <div class="triggerLink">) -- confirmado via HTML, tem que buscar por texto.
        _clicar_visivel(page.get_by_text("Todas", exact=True))
        busca_lista = page.get_by_placeholder("Pesquisar listas")
        busca_lista.click()
        busca_lista.fill("Oportunidades abertas")
        _clicar_visivel(page.get_by_text("Oportunidades abertas", exact=True))
        page.wait_for_selector("table", timeout=20_000)
        print("   [localiza] lista carregada, abrindo uma oportunidade de data valida...", flush=True)

        # qualquer cliente serve (e so um veiculo pra chegar no simulador de
        # preco), mas a data de fechamento NAO pode estar vencida
        _abrir_formulario_proposta(page, page.url)

        modelos_catalogo = _descobrir_catalogo_modelos(page)
        if LIMITE_MODELOS_DEBUG is not None:
            modelos_catalogo = modelos_catalogo[:LIMITE_MODELOS_DEBUG]
        print(f"   [localiza] catalogo descoberto: {len(modelos_catalogo)} modelos", flush=True)

        plano = _carregar_plano()
        plano = _atualizar_catalogo(plano, modelos_catalogo)
        _salvar_plano(plano)

        linhas_totais: list[LinhaPreco] = []
        falhos_seguidos = 0
        while True:
            modelo = _proximo_modelo(plano)
            if modelo is None:
                break
            print(f"   [localiza] modelo: {modelo} (tentativa {plano[modelo]['tentativas'] + 1})", flush=True)
            page.keyboard.press("Escape")  # limpa qualquer dropdown aberto de uma falha anterior
            try:
                linhas = _processar_modelo(page, modelo)
                _gravar_resultado(linhas)
                plano[modelo] = {"status": "concluido", "tentativas": plano[modelo]["tentativas"]}
                linhas_totais.extend(linhas)
                falhos_seguidos = 0
            except Exception as e:
                tentativas = plano[modelo]["tentativas"] + 1
                status = "falhou" if tentativas >= MAX_TENTATIVAS else "erro"
                plano[modelo] = {"status": status, "tentativas": tentativas}
                print(f"   [localiza] modelo {modelo!r} -> {status} (tentativa {tentativas}): {e}", flush=True)
                if status == "falhou":
                    falhos_seguidos += 1
                _salvar_plano(plano)  # antes de abortar: o progresso nao se perde
                if _sessao_caiu(page):
                    raise SessaoExpirada(f"o portal mandou pro login no meio do ciclo (url: {page.url})") from e
                if falhos_seguidos >= MAX_MODELOS_FALHOS_SEGUIDOS:
                    raise RuntimeError(
                        f"{falhos_seguidos} modelos seguidos falharam -- abortando a rodada "
                        "(plano salvo; a proxima rodada retoma)"
                    ) from e
            _salvar_plano(plano)

        print(f"   [localiza] job concluido -- {len(linhas_totais)} linhas nesta execucao", flush=True)
        return linhas_totais
