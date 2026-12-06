# Inovare RPA · Precificação

Robô que entra nos portais das locadoras e coleta preços (mês × km × modelo)
para alimentar o **[Price Intelligence](https://github.com/evanzreal/price-intelligence-inovare)**
(Farol de Preço). Roda 1x/semana via cron/LaunchAgent — sem servidor, sem API.

## Por que é um repositório separado do `inovare-rpa`

O `inovare-rpa` (análise de crédito) roda 24/7 num servidor (`server.py`) que
mantém uma sessão de navegador logada; reiniciá-lo pede login de novo. Como a
precificação roda 1x/semana e não precisa de API, ela vive num processo (e
repositório) totalmente separado — assim mexer/quebrar/testar aqui nunca
derruba o servidor de crédito.

## Estrutura

```
navegador.py          navegador com perfil logado persistente (.perfil_chrome/) — uso manual
cofre.py              Chrome dedicado da Localiza (login vive nele) + clique de vigia
servico_localiza.py   serviço que fica ligado: vigia o login e roda o ciclo diário
enviar_farol.py       confere o CSV e põe na fila de cargas do Farol de Preço
modelos.py             LinhaPreco
precificacao/
├── base.py            contrato CaminhoPreco (coletar)
├── normalizacao.py     de-para nomes/meses/km → base única
├── pipeline.py         roda todos os caminhos, normaliza, concatena
├── unidas/    ⏳ baixar tabela de preço (SEM 2FA — começar aqui)
├── fluor/     ⏳ raspar tela (fácil)
├── sinedrive/ ⏳ filtrar PF/PJ + raspar (sessão cai)
├── localiza/  ✅ simulador "Nova Proposta" (221 modelos × 51 combinações) — roda no serviço diário
├── lm/        ⏳ tempo real, ordem dinâmica (mais difícil)
├── movida/    ⏳ já tem Excel interno (por último)
├── livre/     ⏳ tabela de preços logada
├── nexia/     ⏳ confirmar fluxo (Stellantis)
└── byetech/   ⏳ agregador — pode trazer várias locadoras de uma vez
executar.py            entrypoint (roda o pipeline)
```

Migrado do `inovare-rpa` (`rpa/fluxos/precificacao/`), onde já existia como
esqueleto — só os contratos (`base.py`) e `pipeline.py` estavam prontos; nenhum
caminho de locadora tinha sido implementado ainda.

## Rodar

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
playwright install chromium

# logar nas locadoras uma vez (perfil fica salvo em .perfil_chrome/)
python3 executar.py
```

## Destino dos dados — TODO (etapa 2)

O pipeline hoje só coleta e imprime. Falta:
1. Implementar cada `caminho.py` (começar por Unidas — download direto, sem 2FA).
2. Gerar o Excel no formato que `Price Intelligence/etl/extract.py` espera
   (`Simulador*.xlsx` + `*Livre*.xlsx`) e salvar em
   `Price Intelligence/bases_base/<próximo número>/`.
3. Rodar `etl/extract.py && etl/seed_supabase.py` lá para publicar no Farol.

## Serviço diário da Localiza (o que roda no PC dedicado)

`servico_localiza.py` fica ligado para sempre. Todo dia às **20:00** (hora do PC)
coleta o catálogo inteiro da Localiza (~4h30), confere o CSV e sobe para a **fila de
cargas do Farol** — o mesmo caminho da aba `/bases`, com as travas do ETL. Depois
acompanha a carga e avisa se o Farol recusar.

**Cofre de login.** O login mora num Chrome só da Localiza (`.perfil_localiza/`, porta
9301, só em 127.0.0.1) que sobe separado do Python. Reiniciar ou atualizar o serviço
**não desloga**. A cada 10 min o serviço recarrega o portal e clica na caixa de busca
para a sessão não expirar por inatividade; isso também é a checagem de que o login
continua de pé. Outra plataforma ganharia o próprio cofre (`COFRE_PORTA`/`COFRE_PERFIL`).

**Quando precisa de você:** só se o login cair (portal pediu login, Chrome foi
fechado, PC reiniciou/dormiu). O serviço avisa (log, notificação no Mac e, se
configurado, `ALERTA_WEBHOOK_URL`) e espera; você loga na janela do Chrome dedicado e
ele retoma sozinho, inclusive um ciclo atrasado, de onde parou.

### Instalar (uma vez, no PC dedicado)

Clone na **pasta de usuário** (`~`), não em Documentos/Mesa: no Mac, um LaunchAgent é
barrado pelo sistema ao ler essas pastas. Python 3.9 ou mais novo (o do Mac serve).

```bash
cd ~ && git clone https://github.com/evanzreal/inovare-rpa-precos.git && cd inovare-rpa-precos
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
cp .env.example .env        # preencha SUPA_PROJECTID, SUPA_SECRETKEY (e CARGA_GITHUB_TOKEN)

# 1) sobe o serviço; abre o Chrome dedicado. Faça o login NESSA janela.
#    Deixe este terminal aberto: é ele que roda o ciclo das 20h.
.venv/bin/python servico_localiza.py

# 2) (outro terminal) com o login feito, confira o clique de vigia
.venv/bin/python servico_localiza.py --testar-clique

# 3) só se já passou das 20h e quer o ciclo de hoje: Ctrl-C no terminal 1
#    (o Chrome e o login continuam abertos) e suba de novo com:
.venv/bin/python servico_localiza.py --rodar-agora

# 4) deixar para sempre (Mac): Ctrl-C no terminal 1 e então
bash deploy/mac/instalar.sh
```

Só pode haver **um** serviço por cofre. Se você esquecer um aberto, o segundo avisa no
log e espera o primeiro sair (não rodam juntos). `--testar-clique` pode rodar junto.

Atualizar depois: `bash deploy/mac/atualizar.sh` (reinicia só o Python; o login fica).
No Windows: Agendador de Tarefas → "Ao fazer logon" → `.venv\Scripts\python.exe servico_localiza.py`,
com "reiniciar se falhar"; e desligue a suspensão do PC.

O PC precisa: ligado, **com sessão de usuário aberta** (o Chrome tem janela), sem
dormir e com o Google Chrome instalado. Estado em `saidas/estado_servico.json`, ciclos
anteriores em `saidas/historico/`, log em `saidas/servico.log`.

### Testes

```bash
.venv/bin/python -m unittest discover -s tests -t . -v
.venv/bin/python enviar_farol.py --dry-run     # confere o CSV atual, sem enviar
```
