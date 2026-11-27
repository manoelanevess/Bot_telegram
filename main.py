import argparse
import logging
import os
import re
from datetime import date, datetime, timedelta
from time import monotonic, sleep
from zoneinfo import ZoneInfo

from dotenv import load_dotenv
from google.auth.exceptions import GoogleAuthError

from diario import Leitura, finalizar, ler_data, listar_lidos, resumo_do_mes, revisar_avaliacao
from integracoes import ErroIntegracao, Planilha, Telegram

LOG = logging.getLogger(__name__)
FUSO_DIARIO = ZoneInfo("America/Sao_Paulo")
AJUDA = (
    "Diário de leitura\n\n"
    "/inicio Título, DD/MM/AAAA — registra uma leitura.\n"
    "/lendo — mostra os livros em leitura e seus códigos.\n"
    "/lidos — mostra o histórico de livros concluídos com nota e data de término.\n"
    "/fim Código, DD/MM/AAAA, Nota, Opinião — conclui uma leitura.\n"
    "/editar Código, Nota, Opinião — corrige a avaliação de uma leitura concluída.\n"
    "/resumo — lista os livros concluídos no mês atual com suas notas.\n"
    "/resumo MM/AAAA — consulta outro mês.\n\n"
    "Use hoje no lugar da data de início ou término.\n"
    "Para editar um campo, deixe o outro em branco.\n"
    "/editar 4, 4,\n"
    "/editar 4, , Nova opinião\n\n"
    "A nota é um número inteiro de 1 a 5."
)


def registrar_inicio(planilha: Planilha, codigo: str, argumentos: str, hoje: date) -> str:
    """Usa o ID da mensagem do Telegram como código da leitura."""
    # O último separador vem antes da data. O título pode conter vírgulas.
    separador = max(argumentos.rfind(","), argumentos.rfind("|"))
    if separador < 0:
        raise ValueError("Use /inicio Título, DD/MM/AAAA. A data também pode ser hoje.")
    titulo = argumentos[:separador].strip()
    data_inicio = argumentos[separador + 1:].strip()
    if not titulo or len(titulo) > 150 or "\n" in titulo:
        raise ValueError("Informe um título de até 150 caracteres em uma linha.")
    inicio = ler_data(data_inicio, hoje)
    titulo_normalizado = " ".join(titulo.split()).casefold()

    existente = None
    for _, registro in planilha.listar():
        # Uma reentrega da mesma mensagem tem prioridade sobre outro título igual.
        if registro.codigo == codigo:
            existente = registro
            break
        if (
            existente is None
            and registro.fim is None
            and registro.inicio == inicio
            and " ".join(registro.titulo.split()).casefold() == titulo_normalizado
        ):
            existente = registro

    if existente is None:
        leitura = Leitura(codigo, titulo, inicio)
        planilha.adicionar(leitura)
        status = "Em leitura"
    else:
        leitura = existente
        status = "Leitura já cadastrada"
    return f"{status}: {leitura.titulo}\nInício: {leitura.inicio:%d/%m/%Y}\nCódigo: {leitura.codigo}"


def buscar_leitura(planilha: Planilha, codigo: str) -> tuple[int, Leitura]:
    """Localiza o registro e a linha que será atualizada no Google Sheets."""
    for linha, leitura in planilha.listar():
        if leitura.codigo == codigo:
            return linha, leitura
    raise ValueError("Código de leitura não encontrado. Use /lendo ou consulte a aba Leituras.")


def registrar_fim(planilha: Planilha, argumentos: str, hoje: date) -> str:
    """Encontra a leitura pelo código e grava as informações da conclusão."""
    # Os três primeiros separadores delimitam os campos. O restante é a opinião.
    campos = re.split(r"[,|]", argumentos, maxsplit=3)
    if len(campos) != 4:
        raise ValueError("Use /fim Código, DD/MM/AAAA, Nota, Opinião. A data também pode ser hoje.")
    codigo, data_fim, nota, opiniao = (campo.strip() for campo in campos)
    fim = ler_data(data_fim, hoje)

    linha, leitura = buscar_leitura(planilha, codigo)
    concluida = finalizar(leitura, fim, nota, opiniao)
    if leitura.fim is not None and leitura != concluida:
        raise ValueError("Essa leitura já está concluída. Use /editar para corrigir a avaliação.")
    if leitura != concluida:
        planilha.concluir(linha, concluida)
    return f"Concluído: {leitura.titulo}\nIntervalo: {concluida.dias} dia(s)\nNota: {concluida.nota}/5"


def editar_avaliacao(planilha: Planilha, argumentos: str) -> str:
    """Corrige a nota, a opinião ou ambas na linha de uma leitura concluída."""
    campos = re.split(r"[,|]", argumentos, maxsplit=2)
    if len(campos) != 3:
        raise ValueError("Use /editar Código, Nota, Opinião. Para editar um campo, deixe o outro em branco.")
    codigo, nota, opiniao = (campo.strip() for campo in campos)
    linha, leitura = buscar_leitura(planilha, codigo)
    revisada = revisar_avaliacao(leitura, nota, opiniao)
    if revisada != leitura:
        planilha.editar_avaliacao(linha, revisada.nota if nota else None, revisada.opiniao if opiniao else None)

    resposta = [f"Avaliação atualizada: {leitura.titulo}"]
    if nota:
        resposta.append(f"Nota: {revisada.nota}/5")
    if opiniao:
        resposta.append(f"Opinião: {revisada.opiniao}")
    return "\n".join(resposta)


def listar_em_leitura(planilha: Planilha) -> str:
    em_leitura = [leitura for _, leitura in planilha.listar() if leitura.fim is None]
    if not em_leitura:
        return "Nenhum livro em leitura. Use /inicio para adicionar um."

    # O histórico completo fica na planilha e a resposta cabe numa mensagem.
    recentes = em_leitura[-15:]
    linhas = [f"{leitura.codigo} · {leitura.titulo} · {leitura.inicio:%d/%m/%Y}" for leitura in recentes]
    if len(recentes) < len(em_leitura):
        linhas.append("Consulte os demais livros na aba Leituras da planilha.")
    return "Em leitura\n" + "\n".join(linhas)


def consultar_resumo(planilha: Planilha, argumentos: str, hoje: date) -> str:
    mes = hoje
    if argumentos:
        try:
            mes = ler_data(f"01/{argumentos}")
        except ValueError:
            raise ValueError("Use /resumo MM/AAAA para consultar outro mês.") from None
    resultado = resumo_do_mes([leitura for _, leitura in planilha.listar()], mes)
    return resultado or f"Nenhuma leitura concluída em {mes:%m/%Y}."


def processar_evento(evento: dict, telegram: Telegram, planilha: Planilha, chat_id: int, hoje: date) -> None:
    """Traduz uma mensagem do chat autorizado em uma ação no diário."""
    mensagem = evento.get("message", {})
    chat = mensagem.get("chat", {})
    texto = mensagem.get("text", "").strip()
    if chat.get("id") != chat_id or chat.get("type") != "private" or not texto:
        return

    partes = texto.split(maxsplit=1)
    comando = partes[0].lower()
    argumentos = partes[1] if len(partes) == 2 else ""

    # A data de envio garante o mesmo dia se o Telegram entregar a mensagem após a meia-noite.
    momento_do_envio = mensagem.get("date")
    data_do_envio = hoje if momento_do_envio is None else datetime.fromtimestamp(momento_do_envio, FUSO_DIARIO).date()

    try:
        if comando == "/inicio":
            resposta = registrar_inicio(planilha, str(mensagem["message_id"]), argumentos, data_do_envio)
        elif comando == "/fim":
            resposta = registrar_fim(planilha, argumentos, data_do_envio)
        elif comando == "/editar":
            resposta = editar_avaliacao(planilha, argumentos)
        elif comando == "/lendo":
            resposta = listar_em_leitura(planilha)
        elif comando == "/lidos":
            resposta = listar_lidos([leitura for _, leitura in planilha.listar()])
        elif comando == "/resumo":
            resposta = consultar_resumo(planilha, argumentos, hoje)
        else:
            resposta = AJUDA
    except ValueError as erro:
        # Erros de preenchimento recebem uma orientação. Falhas de rede sobem para o loop.
        resposta = str(erro)

    telegram.enviar(chat_id, resposta)


def retrospectiva_mensal(telegram: Telegram, planilha: Planilha, chat_id: int, hoje: date) -> None:
    """Na primeira execução do mês, verifica se há avaliações do mês anterior."""
    ultimo_mes = hoje.replace(day=1) - timedelta(days=1)
    chave_mes = ultimo_mes.strftime("%Y-%m")
    if planilha.ultimo_mes_verificado() == chave_mes:
        return

    resumo = resumo_do_mes([leitura for _, leitura in planilha.listar()], ultimo_mes)
    if resumo:
        telegram.enviar(chat_id, resumo)
    planilha.marcar_mes_verificado(chave_mes)


def executar(telegram: Telegram, planilha: Planilha, chat_id: int) -> None:
    """Busca mensagens continuamente e verifica a retrospectiva uma vez por dia."""
    offset = None
    verificado_em = None
    retentar_resumo_em = 0.0
    LOG.info("Diário em execução. Pressione Ctrl+C para encerrar.")

    while True:
        try:
            # Confirma cada comando antes de receber o próximo que pode alterar a mesma leitura.
            eventos = telegram.receber(offset, limite=1)
            if eventos:
                evento = eventos[0]
                hoje = datetime.now(FUSO_DIARIO).date()
                processar_evento(evento, telegram, planilha, chat_id, hoje)
                offset = evento["update_id"] + 1
            else:
                offset = None
        except ErroIntegracao as erro:
            LOG.warning("%s Nova tentativa em 5 segundos.", erro)
            sleep(5)

        hoje = datetime.now(FUSO_DIARIO).date()
        if hoje == verificado_em or monotonic() < retentar_resumo_em:
            continue
        try:
            retrospectiva_mensal(telegram, planilha, chat_id, hoje)
            verificado_em = hoje
        except ErroIntegracao as erro:
            LOG.warning("Retrospectiva pendente. %s Nova tentativa após 1 minuto.", erro)
            retentar_resumo_em = monotonic() + 60


def variavel(nome: str) -> str:
    valor = os.getenv(nome, "").strip()
    if not valor:
        raise ValueError(f"Preencha {nome} no .env.")
    return valor


def identificar_chat(telegram: Telegram) -> None:
    """Mostra o ID do chat privado que o usuário vai configurar no .env."""
    identificadores = set()
    for evento in telegram.receber(espera=0):
        chat = evento.get("message", {}).get("chat", {})
        if chat.get("type") == "private":
            identificadores.add(chat["id"])

    if not identificadores:
        print("Envie /start em uma conversa privada com o bot e tente de novo.")
    for chat_id in sorted(identificadores):
        print(f"TELEGRAM_CHAT_ID={chat_id}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Diário de leitura pessoal")
    parser.add_argument("--identificar-chat", action="store_true", help="mostra IDs de chats privados recentes")
    opcoes = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    load_dotenv()

    try:
        token = variavel("TELEGRAM_BOT_TOKEN")
        if not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]+", token):
            raise ValueError("Confira o formato de TELEGRAM_BOT_TOKEN no .env.")
        telegram = Telegram(token)
        if opcoes.identificar_chat:
            identificar_chat(telegram)
            return 0

        id_chat = variavel("TELEGRAM_CHAT_ID")
        if not re.fullmatch(r"[1-9][0-9]*", id_chat):
            raise ValueError("TELEGRAM_CHAT_ID deve ser o número positivo do seu chat privado.")
        id_planilha = variavel("GOOGLE_SHEETS_ID")
        if not re.fullmatch(r"[A-Za-z0-9_-]+", id_planilha):
            raise ValueError("Informe somente o identificador da planilha em GOOGLE_SHEETS_ID.")
        caminho_credencial = variavel("GOOGLE_APPLICATION_CREDENTIALS")
    except (ValueError, ErroIntegracao) as erro:
        LOG.error("%s", erro)
        return 1

    try:
        planilha = Planilha(id_planilha, caminho_credencial)
    except (OSError, ValueError, GoogleAuthError):
        LOG.error("Confira se GOOGLE_APPLICATION_CREDENTIALS aponta para o JSON da conta de serviço.")
        return 1

    try:
        planilha.verificar_estrutura()
        executar(telegram, planilha, int(id_chat))
    except ErroIntegracao as erro:
        LOG.error("%s", erro)
        return 1
    except KeyboardInterrupt:
        LOG.info("Diário encerrado.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
