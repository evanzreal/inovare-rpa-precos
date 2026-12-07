# Padrão: RPA diário, perene, com navegador próprio

Guia para criar (ou recriar) um RPA que **roda todo dia sozinho, fica ligado para
sempre, mantém o login vivo e entrega os dados no banco** — sem nunca depender do
navegador que a pessoa usa. A implementação de referência é a da **Localiza**
(`cofre.py`, `servico_localiza.py`, `enviar_farol.py`, `precificacao/localiza/caminho.py`).
Para outra plataforma (Movida, B2E…), copie o padrão, não o código da Localiza.

Escrito para ser lido por uma pessoa ou por um Claude que vai construir o próximo.

---

## 1. Regras de ouro

1. **Um navegador por plataforma, criado pelo próprio serviço.** Nunca o Chrome do dia
   a dia, nunca "o que já estiver aberto". Perfil próprio, porta própria.
2. **O login vive no navegador, não no processo Python.** O Chrome sobe desacoplado:
   reiniciar, atualizar ou derrubar o Python não desloga.
3. **O Python é visitante.** Conecta por CDP, abre a **própria aba**, trabalha e fecha
   **só a aba dele**. Nunca `browser.close()` / `context.close()` no navegador do cofre.
4. **Humano só entra para logar.** Usuário, senha e aprovação no celular são sempre
   manuais. O serviço detecta a queda, avisa e espera — não tenta logar sozinho.
5. **Nunca escrever direto no banco de produção.** Entregar numa fila que tenha
   conferências (ver §7). Preço no banco sem o arquivo no acervo é revertido em silêncio.
6. **Falhar alto.** Todo caminho que não completa gera aviso. Nada de "rodou" sem prova.
7. **Um serviço não encosta no outro.** Cada plataforma tem seu cofre, seu estado, seu
   rótulo de serviço. Dá para trocar/atualizar um sem tocar nos demais.

## 2. "Referencio o navegador que já está aberto ou crio um novo?"

**Sempre cria um novo e dedicado — nunca referencia um aberto.** Detalhe importante:
ele é criado **uma vez e reaproveitado** enquanto existir; não é recriado a cada
execução (recriar = perder o login).

| | Chrome do dia a dia | Cofre (dedicado) |
|---|---|---|
| Quem abre | você | o serviço, se a porta não responder |
| Perfil | o seu | `.perfil_<plataforma>/` só dele |
| Porta de depuração | nenhuma | uma por plataforma, **só 127.0.0.1** |
| Serviço conecta nele? | **nunca** | sempre |
| Se o Python reiniciar | — | Chrome continua; o serviço reconecta |
| Se o Chrome fechar | — | serviço sobe outro e avisa: **deslogou** |

Por quê: (a) Chrome 136+ **bloqueia** a porta de depuração no perfil padrão — só
funciona com `--user-data-dir` próprio; (b) a porta dá controle total do navegador
logado, então fica só no localhost; (c) você faz manutenção em um serviço sem quebrar
os outros; (d) o RPA nunca mexe nas suas abas.

## 3. Arquitetura

```
 Chrome dedicado (1 por plataforma)         Serviço Python (reinicia à vontade)
 ┌──────────────────────────────┐          ┌─────────────────────────────────┐
 │ perfil .perfil_X  porta 930N │◄──CDP────│ cofre.conectar()                │
 │ aba 1: "vigia" (portal)      │          │  vigia: recarrega + clique a    │
 │ aba N: aba do visitante      │          │         cada 10 min             │
 │ LOGIN MORA AQUI              │          │  ciclo diário 20:00             │
 └──────────────────────────────┘          │  conferir → enviar → acompanhar │
        sobe separado (setsid)             └───────────────┬─────────────────┘
        sobrevive ao Python                                │ HTTPS
                                                 fila de cargas (Supabase)
                                                           │
                                               GitHub Action → ETL com travas → banco
```

## 4. Peças e contratos

| Arquivo | Responsabilidade | Contrato |
|---|---|---|
| `cofre.py` | Sobe/acha o Chrome dedicado, conecta, vigia | `conectar(playwright)` → `(browser, context)`; `aba_vigia`; `esta_logado` (passivo); `clique_de_vigia` |
| `<plataforma>/caminho.py` | Coleta de uma plataforma | `coletar(context, esperar_login_s)`; abre/fecha só a própria aba; levanta `SessaoExpirada` |
| `enviar_<destino>.py` | Conferir e entregar | `validar(csv, plano)` → problemas/avisos; `enviar(...)` → `(id, disparo)`; `conferir_carga(id)` |
| `servico_<plataforma>.py` | Laço, agenda, estado, avisos | roda para sempre; só depende dos três acima |
| `deploy/` | Autoinício | LaunchAgent (Mac) / tarefa "ao fazer logon" (Windows) |
| `tests/` | Tudo que roda sem portal | agenda, conferência, envio (rede simulada) |

### Cofre — o que não pode faltar
- Argumentos do Chrome: `--user-data-dir`, `--remote-debugging-port`, `--no-first-run`,
  `--no-default-browser-check`, `--lang=pt-BR --accept-lang=pt-BR`,
  `--window-size=1440,900`, `--password-store=basic` e os três
  `--disable-background-timer-throttling / renderer-backgrounding / backgrounding-occluded-windows`
  (aba em segundo plano não pode ser adormecida).
- **Janela visível** (o login é manual). Janela grande: portais escondem o menu em tela pequena.
- Subir **desacoplado**: `start_new_session=True` (Mac/Linux) ou `DETACHED_PROCESS` (Windows).
  No launchd, `AbandonProcessGroup=true`. Sem isso o reinício do Python leva o Chrome junto.
- Porta e perfil por variável (`COFRE_PORTA`, `COFRE_PERFIL`), nunca fixos no código.
- `browser.contexts[0]` é o contexto que carrega os cookies do login.
- Cookie de sessão só vive com o Chrome aberto: fechar o Chrome, reiniciar o PC ou
  deixar dormir = logar de novo. O PC precisa de **sessão de usuário aberta**.

### Vigia (manter a sessão viva)
- **Recarregar o portal** (`goto`) é o que renova a inatividade — é uma requisição ao
  servidor. Clique sozinho, só no navegador, não renova nada.
- Depois, um **clique real** num elemento inofensivo que só existe logado (na Localiza,
  a caixa de busca `Search...`; só ganha foco). Esse mesmo elemento é a checagem de login.
- Deslogado → **só olha**, não recarrega: recarregar atrapalha quem digita senha/2FA.
- A vigia é a **primeira aba**; nunca procurar a aba por URL (durante o login a URL muda
  e abrir outra aba atrapalha quem está logando).
- **Armadilha do Playwright síncrono (pegou no 1º uso real):** os eventos do navegador
  ("a aba navegou") só são processados quando o Python chama o Playwright. Com
  `time.sleep` entre checagens, `page.url` fica **congelada** no valor antigo — o serviço
  subia no `/login`, você logava e ele seguia "deslogado" para sempre. Regra: antes de
  ler `page.url`, faça uma ida-e-volta (`page.title()`), e espere com
  `page.wait_for_timeout`, nunca `time.sleep`. Teste com **duas conexões** (uma navega,
  a outra checa), não só com conexão nova — conexão nova sempre lê a URL atual.
- Limites que o clique **não resolve**: expiração absoluta imposta pelo portal e
  revalidação de dispositivo (2FA periódico). Para isso existe o aviso de queda.

## 5. Agenda e retomada (funções puras, testadas)

- `referencia(agora, hora)`: antes das 20h ainda vale o ciclo de **ontem**. Se o login
  caiu às 20h e voltou às 3h, o ciclo atrasado roda ao voltar (não espera o dia seguinte).
- `ciclo_devido(agora, estado, hora)`: falso se `ultimo_ok >= referencia`; respeita
  espera após falha (30 min) e o teto de **3 tentativas/dia**. Dia novo recomeça limpo.
- **Queda de login não gasta tentativa** (não é defeito de código).
- **Primeira instalação não dispara ciclo.** `ultimo_ok` começa na referência de agora;
  o primeiro ciclo é o próximo horário. Para rodar já: `--rodar-agora`.
- Estado em JSON (`saidas/estado_servico.json`), gravação atômica (tmp + `os.replace`).
- **Uma instância por cofre.** Trava = porta local `COFRE_PORTA + 1000` (o sistema solta
  sozinho quando o processo morre; nunca sobra trava velha). A segunda instância **espera**
  a primeira sair, em vez de rodar junto. Dois serviços no mesmo Chrome = dois ciclos no
  mesmo plano.
- Novo ciclo **arquiva** plano e resultado anteriores em `saidas/historico/` (não apaga).

## 6. Coletor: regras para ciclos longos

- **Máquina de estados** em CSV (`pendente | concluido | erro | falhou`), gravação por
  modelo; retoma de onde parou. `falhou` volta a `pendente` a cada rodada nova.
- **Disjuntor:** `SessaoExpirada` se a URL cair em `/login`, `/identity/`, `/secur/`;
  aborta após 4 itens **seguidos** em `falhou`. Sem isso, sessão caída "falha" o
  catálogo inteiro durante horas.
- **Sempre `try/finally` fechando a própria aba.** Aba vazada acumula no cofre.
- Esperar login: 180 s no uso manual; ~20 s no serviço (se não está logado, falhar rápido).
- Salvar o plano **antes** de abortar.

## 7. Entrega: fila, não escrita direta

Caminho do Farol de Preço (repo `price-intelligence-inovare`):

`CSV → bucket privado farol-bases → linha em farol_cargas (estado "recebida") →
Action carga.yml → etl/carga_nova.py → banco + acervo bases_base/N`.

- O ETL **recusa** fonte que encolheu > 10% e identifica o arquivo **pelo cabeçalho**.
- Conferência no robô **antes** de enviar (espelha e antecipa o ETL): cabeçalho exato;
  PMT e km excedente numa faixa de sanidade; sem duplicata; mesmo nº de linhas por
  modelo; modelos do CSV = modelos do plano; faltantes ≤ 3% (acima disso não sobe).
- `--forcar` existe para decisão humana; o serviço **nunca** força.
- Depois de subir, **acompanhar** a carga em `farol_cargas` e avisar se `recusada`.
- **Acionar a Action na hora** (`workflow_dispatch` de `carga.yml`) com token de escopo
  fino (**só "Actions: write"**). Sem ele a carga espera a "Carga agendada", que no
  papel roda de 20 em 20 min (dias úteis 8h–20h) mas **na prática rodou 3 vezes em ~3
  dias** (o GitHub atrasa/pula agendamentos). Não conte com ela.
- Segredos só no `.env` (gitignored): `SUPA_PROJECTID`, `SUPA_SECRETKEY` (acesso
  **total** ao banco), `CARGA_GITHUB_TOKEN`. Mensagens de erro nunca incluem a chave.
- **Conferir a chave ao subir o serviço e antes de cada ciclo, sem escrever nada**
  (`enviar_farol.checar_chave`: ler o bucket privado, que só a chave secreta enxerga).
  No 1º ciclo real (06→07/12/2026) colaram a chave **pública** (`sb_publishable_…`) no
  lugar da secreta (`sb_secret_…`): 4h30 de coleta perfeita e o envio negado no fim
  com `new row violates row-level security policy`. Erro de configuração tem que
  aparecer no minuto 0, não no fim. Reenviar uma coleta pronta:
  `enviar_farol.py --data AAAA-MM-DD`.

## 8. Avisos

`alertar(estado, texto, chave, cada_min)`: sempre no log; notificação do sistema no
Mac (texto passado como **argumento** do osascript, nunca dentro do script);
`ALERTA_WEBHOOK_URL` opcional (POST de texto puro, serve para ntfy.sh). Lembrete de
"continua deslogado" a cada 2 h; mensagens sem dado de cliente.
Avisar em: deslogou / voltou · ciclo falhou (tentativa n/3) · desistiu do dia ·
enviado · Farol carregou · Farol recusou · aviso de conferência.

## 9. Operação

**Instalar (uma vez, no PC dedicado)** — ver `README.md` ("Serviço diário"):
clone **na pasta de usuário** (`~`; no Mac o LaunchAgent é barrado em Documentos/Mesa) →
venv → `.env` → `servico_localiza.py` (loga na janela; fica rodando) → `--testar-clique`
em outro terminal → para deixar para sempre, Ctrl-C e `deploy/mac/instalar.sh`.
Python 3.9+ (todos os módulos usam `from __future__ import annotations`; o 3.9 do Mac serve).

**Atualizar sem derrubar login:** `deploy/mac/atualizar.sh` (`git pull` →
`pip install` → `launchctl kickstart -k`). Só o Python reinicia. Se pegar ciclo em
andamento, ele retoma do plano.

**Quando o login cai:** chega o aviso → você abre a janela do Chrome dedicado →
loga (senha + aprovação no celular) → o serviço percebe em ≤ 15 s e retoma.

**O PC precisa:** ligado, sessão aberta, sem suspensão (o serviço segura com
`caffeinate`/`SetThreadExecutionState`, mas tampa fechada de notebook dorme mesmo
assim), Chrome instalado, relógio no fuso de Brasília (`HORA_DIARIA` é hora do PC).

## 10. Checklist: criar o cofre de OUTRA plataforma

1. Escolha **porta** e **perfil** (sugestão: Localiza 9301 · Movida leads 9311 ·
   Movida cobrança 9312 · B2E 9313; **9302 é do VPS de crédito**, não reutilizar).
2. Copie `cofre.py`; troque `PORTAL`, o seletor de "estou logado" e o clique inofensivo.
3. Escreva `<plataforma>/caminho.py` com o contrato de `coletar(context, esperar_login_s)`:
   aba própria, `try/finally`, `SessaoExpirada`, plano em CSV, disjuntor.
4. Defina a **conferência** do que ela coleta (cabeçalho, faixas, contagens).
5. Escolha o destino **com travas** (fila/ETL). Se não houver, crie a fila antes.
6. Copie `servico_<...>.py`; mude hora, rótulos, arquivo de estado.
7. Teste o que dá sem portal (agenda, conferência, envio com rede simulada) e o cofre
   com **Chrome descartável** (perfil temporário, porta alta, página local) — como em §11.
8. Primeira execução **acompanhada**: login manual → `--testar-clique` → `--rodar-agora`.
9. Só então LaunchAgent/Tarefa. Cada plataforma com **rótulo próprio** de serviço.

## 11. Como foi testado (e como repetir)

`python -m unittest discover -s tests -t . -v` (28 testes: conferência, agenda, envio, trava, chave),
verdes no Python 3.14 e no 3.9 do Mac.
`python enviar_farol.py --dry-run` confere o CSV atual sem enviar.
Cofre com Chrome descartável: `COFRE_PORTA=9399 COFRE_PERFIL=<tmp> COFRE_HEADLESS=1`,
página local com `<input placeholder="Search...">` (no 3.14 e no 3.9). Verificado: Chrome escuta só em
`127.0.0.1`; o clique real dá foco no campo; o visitante abre e fecha só a aba dele; URL
`/login` = deslogado; **o Chrome sobrevive à saída do Python**.

## 12. O que NÃO está verificado (honestidade)

- Efeito real do vigia no portal da Localiza (tempo de inatividade/expiração absoluta).
- Placeholder `Search...` com o Chrome dedicado (idioma): `--lang/--accept-lang=pt-BR`
  foram postos para manter o comportamento anterior, mas não foi visto ao vivo.
- Envio real ao Supabase e o disparo real da Action (testados só com rede simulada;
  a checagem da chave foi testada ao vivo, só leitura).
- LaunchAgent e Windows (scripts só tiveram a sintaxe conferida).
- ~~Ciclo completo de ~4h30 dentro do serviço~~ — verificado em 06→07/12/2026: 225
  modelos, 11.475 linhas, conferência OK, no domínio novo (o envio falhou pela chave).

## 13. Prompt para pedir o próximo

> Crie o serviço diário da plataforma **X** seguindo `docs/PADRAO_RPA_DIARIO.md` do
> repo inovare-rpa-precos: cofre de login em Chrome dedicado (perfil e porta próprios,
> nunca o navegador do usuário), vigia com recarga + clique, ciclo às HH:MM com
> retomada, conferência do resultado, entrega por fila com travas, avisos e testes
> sem portal. Use a Localiza como referência. Porta: ____ . Destino: ____ .
