from datetime import date
from urllib.parse import quote

import requests
from google.auth.exceptions import GoogleAuthError
from google.auth.transport.requests import AuthorizedSession
from google.oauth2.service_account import Credentials

from diario import Leitura

COLUNAS = ["Código", "Título", "Início", "Término", "Nota", "Opinião", "Dias", "Situação"]
LIMITE_MENSAGEM_TELEGRAM = 4096


class ErroIntegracao(Exception):
    """Falha de comunicação ou dados inválidos vindos de um serviço."""


def requisitar_json(sessao, metodo: str, url: str, servico: str, **opcoes) -> dict:
    # As mensagens de erro omitem a URL, que pode conter o token do Telegram.
    try:
        resposta = sessao.request(metodo, url, allow_redirects=False, **opcoes)
    except requests.Timeout:
        raise ErroIntegracao(f"{servico}: tempo limite da requisição excedido.") from None
    except (requests.RequestException, GoogleAuthError):
        raise ErroIntegracao(f"{servico}: falha de conexão ou autenticação.") from None

    if not 200 <= resposta.status_code < 300:
        raise ErroIntegracao(f"{servico}: resposta HTTP {resposta.status_code}.")
    try:
        dados = resposta.json()
    except ValueError:
        raise ErroIntegracao(f"{servico}: a resposta não é um JSON válido.") from None
    if not isinstance(dados, dict):
        raise ErroIntegracao(f"{servico}: formato de resposta inesperado.")
    return dados


class Telegram:
    def __init__(self, token: str):
        self._url = f"https://api.telegram.org/bot{token}"
        self._sessao = requests.Session()

    def _chamar(self, metodo: str, dados: dict, timeout: int = 10):
        resposta = requisitar_json(
            self._sessao, "POST", f"{self._url}/{metodo}", "Telegram",
            json=dados, timeout=timeout,
        )
        if resposta.get("ok") is not True or "result" not in resposta:
            raise ErroIntegracao(f"Telegram: resposta inesperada de {metodo}.")
        return resposta["result"]

    def receber(self, offset: int | None = None, espera: int = 20, limite: int | None = None) -> list[dict]:
        """Mantém a requisição aberta enquanto espera novas mensagens."""
        dados = {"timeout": espera, "allowed_updates": ["message"]}
        if offset is not None:
            dados["offset"] = offset
        if limite is not None:
            dados["limit"] = limite
        eventos = self._chamar("getUpdates", dados, timeout=espera + 10)
        if not isinstance(eventos, list):
            raise ErroIntegracao("Telegram: a resposta de getUpdates não contém uma lista.")
        return eventos

    def enviar(self, chat_id: int, texto: str) -> None:
        # Para listas longas, divide entre linhas sempre que possível.
        while len(texto) > LIMITE_MENSAGEM_TELEGRAM:
            corte = texto.rfind("\n", 0, LIMITE_MENSAGEM_TELEGRAM + 1)
            if corte <= 0:
                corte = LIMITE_MENSAGEM_TELEGRAM
            self._chamar("sendMessage", {"chat_id": chat_id, "text": texto[:corte]})
            texto = texto[corte:].removeprefix("\n")
        if texto:
            self._chamar("sendMessage", {"chat_id": chat_id, "text": texto})


class Planilha:
    def __init__(self, identificador: str, caminho_credencial: str):
        escopo = "https://www.googleapis.com/auth/spreadsheets"
        credencial = Credentials.from_service_account_file(caminho_credencial, scopes=[escopo])
        self._sessao = AuthorizedSession(credencial, refresh_timeout=10)
        self._url = f"https://sheets.googleapis.com/v4/spreadsheets/{identificador}/values"

    def _ler(self, intervalo: str) -> list[list]:
        url = f"{self._url}/{quote(intervalo, safe='')}"
        dados = requisitar_json(self._sessao, "GET", url, "Google Sheets", timeout=10)
        return dados.get("values", [])

    def _gravar(self, metodo: str, intervalo: str, valores: list, anexar: bool = False) -> None:
        url = f"{self._url}/{quote(intervalo, safe='')}"
        # RAW mantém datas armazenadas como texto ISO e opiniões como texto literal.
        parametros = {"valueInputOption": "RAW"}
        if anexar:
            url += ":append"
            parametros["insertDataOption"] = "INSERT_ROWS"
        requisitar_json(
            self._sessao, metodo, url, "Google Sheets",
            params=parametros, json={"values": [valores]}, timeout=10,
        )

    def verificar_estrutura(self) -> None:
        if self._ler("Leituras!A1:H1") != [COLUNAS]:
            raise ErroIntegracao("Google Sheets: confira o cabeçalho da aba Leituras no README.")
        self._ler("Controle!A2")

    def listar(self) -> list[tuple[int, Leitura]]:
        """Lê o histórico, guardando a linha para atualizar a leitura certa."""
        leituras = []
        for linha, celulas in enumerate(self._ler("Leituras!A2:F"), start=2):
            if not any(celulas):
                continue
            # O Sheets omite células vazias no fim de uma linha.
            codigo, titulo, inicio, fim, nota, opiniao = (celulas + [""] * 6)[:6]
            try:
                leitura = Leitura(
                    str(codigo), titulo, date.fromisoformat(inicio),
                    date.fromisoformat(fim) if fim else None,
                    int(nota) if nota else None, opiniao,
                )
            except (TypeError, ValueError):
                raise ErroIntegracao(f"Google Sheets: dados inválidos na linha {linha} de Leituras.") from None
            leituras.append((linha, leitura))
        return leituras

    def adicionar(self, leitura: Leitura) -> None:
        valores = [leitura.codigo, leitura.titulo, leitura.inicio.isoformat(), "", "", "", "", "Em leitura"]
        self._gravar("POST", "Leituras!A1:H", valores, anexar=True)

    def concluir(self, linha: int, leitura: Leitura) -> None:
        valores = [leitura.fim.isoformat(), leitura.nota, leitura.opiniao, leitura.dias, "Concluído"]
        self._gravar("PUT", f"Leituras!D{linha}:H{linha}", valores)

    def editar_avaliacao(self, linha: int, nota: int | None, opiniao: str | None) -> None:
        """Grava somente as células da avaliação que a pessoa quer corrigir."""
        if nota is not None and opiniao is not None:
            self._gravar("PUT", f"Leituras!E{linha}:F{linha}", [nota, opiniao])
        elif nota is not None:
            self._gravar("PUT", f"Leituras!E{linha}", [nota])
        elif opiniao is not None:
            self._gravar("PUT", f"Leituras!F{linha}", [opiniao])

    def ultimo_mes_verificado(self) -> str:
        valores = self._ler("Controle!A2")
        return str(valores[0][0]) if valores else ""

    def marcar_mes_verificado(self, mes: str) -> None:
        self._gravar("PUT", "Controle!A2", [mes])
