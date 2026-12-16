# Monitor de vagas de nutricionista no RJ (foco em oncologia)

Todo dia às 07:07 (horário de Brasília), o GitHub Actions faz quatro coisas. Às 15:47 roda de novo,
como reserva, porque o GitHub às vezes atrasa ou pula horários agendados:

1. Busca vagas de nutricionista no estado do RJ em várias fontes.
2. Separa as vagas em quatro abas: **Nutricionista oncológica**, **Nutricionista clínica**, **Nutricionista geral** e **Concursos**.
3. Marca como **nova** cada vaga que apareceu pela primeira vez desde a última execução.
4. Publica uma página com o resultado no GitHub Pages.

Na página, duas caixas filtram por local: **Cidade do Rio de Janeiro** e **Outras cidades do RJ**. Vagas sem cidade definida, como "Rio de Janeiro e Região", aparecem quando qualquer uma das duas está marcada.

## Fontes

| Fonte | Como é lida | Observação |
|---|---|---|
| Gupy | API pública do portal | Traz a descrição completa. Usada por Rede D'Or, Oncoclínicas e muitos hospitais |
| Vagas.com | página de busca | |
| Catho | página de busca (estado do RJ) | |
| InfoJobs | página de busca (RJ) | |
| PCI Concursos | página do cargo nutricionista | Concursos do RJ e nacionais |
| LinkedIn | busca pública sem login | Os termos do LinkedIn proíbem coleta automática. Falha com frequência |
| Google Jobs | SerpAPI | **Opcional, precisa de chave.** Cobre Indeed, Glassdoor, BNE e sites de hospitais |

O BNE e o Indeed recusam acesso automatizado (erro 403). Por isso não são lidos diretamente: só aparecem pelo Google Jobs.

Sites mudam de layout sem aviso. Quando uma fonte falha, a página mostra o erro na tabela "Fontes nesta atualização" e as outras fontes seguem funcionando.

## Como uma vaga entra na faixa "oncologia"

O monitor procura estes termos no título, no nome da empresa e na descrição: oncologia, onco, câncer, quimioterapia, radioterapia, tumor, TMO, cuidados paliativos, Oncoclínicas e INCA. Se o termo aparece só na descrição (por exemplo, "pós em oncologia desejável"), a vaga ganha um selo mais claro. Para mudar a lista, edite `TERMOS_ONCO` em `monitor.py`.

## Aviso por e-mail de vaga oncológica

Quando aparece na aba oncológica uma vaga que ainda não foi avisada, o workflow abre uma **issue** no repositório e a atribui ao dono. O GitHub manda essa issue por e-mail para o endereço da conta. Cada vaga é avisada uma vez só: a lista das já avisadas fica em `dados/vagas.json`, no campo `avisadas`.

Para conferir se o e-mail chega, rode o workflow manualmente marcando **"Mandar um aviso de teste"**. Se o e-mail não chegar, veja em github.com/settings/notifications se a opção de e-mail está ligada para Issues.

## Colocar no ar (uma vez só)

1. Crie um repositório **público** no GitHub e envie esta pasta para ele. O GitHub Pages gratuito exige repositório público. O repositório guarda só as vagas, nenhum dado pessoal.
2. **Settings → Pages**: em *Source*, escolha *Deploy from a branch*. Selecione a branch `main` e a pasta `/docs`.
3. **Actions**: abra "Busca diária de vagas" e clique em *Run workflow* para a primeira execução.
4. A página fica em `https://<seu-usuario>.github.io/<nome-do-repositorio>/`.

### Opcional: Google Jobs

1. Crie uma conta gratuita em serpapi.com e copie a API key.
2. No repositório, vá em **Settings → Secrets and variables → Actions → New repository secret**.
3. Crie um secret com o nome `SERPAPI_KEY` e cole a chave como valor.

O Google Jobs é consultado no máximo uma vez por dia, mesmo que o workflow rode duas vezes. São até
4 buscas por dia, cerca de 120 por mês. O plano gratuito tem 250.

## Rodar no computador

```
pip install -r requirements.txt
python monitor.py
```

Depois, abra o arquivo `docs/index.html` no navegador.
