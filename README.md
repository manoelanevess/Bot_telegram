# Diário de Leitura

## Sobre o projeto

O diário guarda a data de início e de término de cada livro, uma nota e uma avaliação pessoal. Pelo Telegram, você registra a leitura e recebe a confirmação com o intervalo em dias. O Google Sheets guarda o histórico e o bot usa as avaliações para montar uma retrospectiva mensal.

## Arquitetura e fluxo

```mermaid
flowchart LR
    A[Mensagem no Telegram] -->|JSON por HTTPS| B[Bot em Python]
    B --> C[Valida datas e nota, calcula dias e agrega avaliações]
    C <-->|API REST por HTTPS| D[Google Sheets]
    C -->|Confirmação e retrospectiva| A
    E[Virada do mês] --> B
```

- `diario.py` tem as regras de leitura, a validação de datas e notas e o cálculo da retrospectiva.
- `main.py` recebe as mensagens, escolhe a ação, envia a resposta e verifica a virada do mês.
- `integracoes.py` chama as APIs do Telegram e do Google Sheets e trata falhas HTTP.

Quando a pessoa manda `/inicio`, a automação valida a entrada e acrescenta uma linha em `Leituras`. Com `/fim`, ela procura o código, valida a avaliação e atualiza a mesma linha. O comando `/editar` atualiza a nota, a opinião ou as duas na linha da leitura concluída. A retrospectiva usa o mês da **data de término**. A maior nota vence e, em caso de empate, aparece o livro concluído mais recentemente.

Ao repetir `/inicio` para o mesmo título e data de início, o bot devolve o código da leitura que está em andamento. Ele confirma cada mensagem com o Telegram antes de processar a seguinte.

O atalho `hoje` usa a data de envio da mensagem no fuso de São Paulo. O bot também usa esse fuso para verificar o mês anterior na primeira execução do mês. Se houver leituras concluídas, ele envia a retrospectiva e registra o mês verificado na aba `Controle`. Mantenha uma instância do programa rodando para receber as mensagens e a retrospectiva automaticamente.

## Tecnologias e APIs

- Python 3.11 ou mais recente, `requests` para HTTP e `python-dotenv` para a configuração local.
- Telegram Bot API para consultar mensagens por *long polling* com `getUpdates` e responder com `sendMessage`.
- Google Sheets API v4 para consultar e atualizar a planilha. O `google-auth` autentica com a conta de serviço.
- HTTPS e JSON nas duas integrações. O bot valida as datas e a nota antes de gravar, calcula o intervalo entre as datas e agrega os registros por mês de conclusão.

O bot aceita comandos de um único chat privado identificado no `.env`. As chamadas têm limites de tempo e os erros ficam no terminal. Se uma mensagem já gravada for recebida de novo, o código da leitura permite retomar o fluxo sem inserir outra linha. A confirmação só é enviada depois da gravação.

## Pré-requisitos e como executar

Abra o PowerShell na pasta do projeto. Se o ambiente `.venv` já estiver instalado, siga para a configuração dos serviços.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
```

Se estiver reutilizando o `.venv` e ainda precisar do `.env`, execute apenas a linha `Copy-Item` uma vez.

### 1. Telegram

1. No Telegram, fale com `@BotFather` e envie `/newbot` para criar um bot.
2. Coloque o token no campo `TELEGRAM_BOT_TOKEN` do `.env`.
3. Abra uma conversa privada com o bot recém-criado e envie `/start`.
4. Execute o comando abaixo e copie o número exibido para `TELEGRAM_CHAT_ID` no `.env`. [Tutorial oficial do Telegram](https://core.telegram.org/bots/tutorial)

```powershell
.\.venv\Scripts\python.exe main.py --identificar-chat
```

### 2. Google Sheets

1. Em um projeto do Google Cloud, ative a **Google Sheets API**, crie uma conta de serviço e gere uma chave JSON para ela. Guarde a chave em `credenciais/google-sheets.json` ou ajuste `GOOGLE_APPLICATION_CREDENTIALS` no `.env` para o local onde a guardou. [Credenciais do Google Workspace](https://developers.google.com/workspace/guides/create-credentials) · [Chaves de contas de serviço](https://docs.cloud.google.com/iam/docs/keys-create-delete)
2. Crie uma planilha com as abas `Leituras` e `Controle`. Cole a linha abaixo na célula `A1` de `Leituras`. Os oito campos são separados por tabulação.

   ```text
   Código	Título	Início	Término	Nota	Opinião	Dias	Situação
   ```

3. Em `Controle`, escreva `Último mês verificado` em `A1` e deixe `A2` vazia para o bot preencher.
4. Compartilhe a planilha como **Editor** com o e-mail da conta de serviço. O endereço está no campo `client_email` do JSON. Coloque em `GOOGLE_SHEETS_ID` o trecho da URL da planilha entre `/d/` e `/edit`.

O `.env` e a pasta `credenciais` estão no `.gitignore`. Para compartilhar o projeto, use o `.env.example` com os campos de exemplo e mantenha as credenciais reais no seu ambiente.

### 3. Inicialização

```powershell
.\.venv\Scripts\python.exe main.py
```

O terminal indica quando o diário está em execução. Use `Ctrl+C` para encerrar. Caso receba HTTP 403 do Sheets, confira se a API foi ativada e se a conta de serviço tem acesso de edição à planilha. Para HTTP 401 do Telegram, confira o token em `TELEGRAM_BOT_TOKEN`.

## Atalhos no Telegram

- `/inicio Depois daquele verão, hoje` registra o começo da leitura no dia em que você enviou a mensagem.
- `/fim CODIGO, hoje, 5, Gostei dos personagens, principalmente do protagonista` registra a conclusão na data de envio.
- `/editar CODIGO, 4,` altera a nota de uma leitura concluída.
- `/editar CODIGO, , Gostei dos personagens e do final` altera a opinião.
- `/editar CODIGO, 4, Gostei dos personagens e do final` altera a nota e a opinião juntas.
- `/lidos` mostra o histórico completo de livros concluídos, com a nota e a data de término, dos mais recentes aos mais antigos.
- `/resumo` lista todos os livros concluídos no mês atual com as respectivas notas. Use `/resumo MM/AAAA` para consultar outro mês.

Use o código exibido pelo bot ao registrar o livro ou consulte a coluna **Código** da aba `Leituras`.

## Demonstração

1. Envie `/inicio Duna, 10/11/2026` e mostre a nova linha na planilha. Anote o código retornado pelo bot.
2. Envie `/lendo` para ver os livros em andamento. Use o código recebido no lugar de `CODIGO` e mande `/fim CODIGO, 09/11/2026, 5, Gostei dos personagens`. O bot vai pedir que você corrija a data.
3. Envie `/fim CODIGO, 18/11/2026, 5, Gostei dos personagens`. Mostre a mesma linha com situação `Concluído`, nota `5` e intervalo de **8 dias**.
4. Envie `/editar CODIGO, 4,` e confira a nota `4` na mesma linha.
5. Envie `/resumo 11/2026` para ver como a nota corrigida entra na retrospectiva.

Após validar com as contas reais, registre uma captura da confirmação no Telegram e da linha atualizada no Sheets para a entrega.

Para rodar os testes locais com respostas simuladas das APIs, use:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

## Melhorias futuras

- Adicionar ao bot botões para escolher qual leitura concluir.
- Adicionar uma retrospectiva anual com a evolução do total de livros por mês.
