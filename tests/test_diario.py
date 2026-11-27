import unittest
from datetime import date, datetime, timezone
from unittest.mock import Mock, patch
from urllib.parse import unquote

import requests

from diario import Leitura, finalizar, ler_data, resumo_do_mes
from integracoes import ErroIntegracao, LIMITE_MENSAGEM_TELEGRAM, Planilha, Telegram
from main import executar, processar_evento, retrospectiva_mensal


def resposta_http(dados: dict, status: int = 200) -> Mock:
    resposta = Mock(status_code=status)
    resposta.json.return_value = dados
    return resposta


def evento(texto: str, codigo: int = 101, chat_id: int = 42, enviado_em: datetime | None = None) -> dict:
    mensagem = {
        "message_id": codigo,
        "chat": {"id": chat_id, "type": "private"},
        "text": texto,
    }
    if enviado_em is not None:
        mensagem["date"] = int(enviado_em.timestamp())
    return {
        "update_id": codigo + 100,
        "message": mensagem,
    }


class TestRegrasDoDiario(unittest.TestCase):
    def test_valida_datas_e_calcula_o_intervalo(self):
        leitura = Leitura("101", "Duna", ler_data("10/11/2026"))
        concluida = finalizar(leitura, ler_data("18/11/2026"), "5", "Gostei da história")
        self.assertEqual(concluida.dias, 8)
        self.assertEqual(finalizar(leitura, leitura.inicio, "3", "Rápido").dias, 0)

        with self.assertRaisesRegex(ValueError, "data válida"):
            ler_data("31/02/2026")
        with self.assertRaisesRegex(ValueError, "posterior"):
            finalizar(leitura, ler_data("09/11/2026"), "5", "Gostei")
        with self.assertRaisesRegex(ValueError, "de 1 a 5"):
            finalizar(leitura, ler_data("18/11/2026"), "6", "Gostei")

    def test_resumo_filtra_pela_data_de_termino_e_calcula_media(self):
        inicio = date(2026, 10, 20)
        leituras = [
            Leitura("1", "Duna", inicio, date(2026, 11, 2), 5, "Melhor do mês"),
            Leitura("2", "Outro livro", inicio, date(2026, 11, 5), 4, "Boa leitura"),
            Leitura("3", "De outubro", inicio, date(2026, 10, 23), 1, "Difícil"),
            Leitura("4", "Em andamento", inicio),
        ]
        resumo = resumo_do_mes(leituras, date(2026, 11, 30))
        self.assertIn("Livros concluídos: 2", resumo)
        self.assertIn("Nota média: 4,5/5", resumo)
        self.assertIn("Maior nota: Duna", resumo)
        self.assertIn("• Duna · 5/5", resumo)
        self.assertIn("• Outro livro · 4/5", resumo)
        self.assertNotIn("• De outubro", resumo)
        self.assertNotIn("• Em andamento", resumo)
        self.assertIsNone(resumo_do_mes(leituras, date(2026, 12, 1)))

    def test_resumo_inclui_leitura_concluida_com_nota_vazia(self):
        leitura = Leitura("1", "Duna", date(2026, 11, 2), date(2026, 11, 5))
        resumo = resumo_do_mes([leitura], date(2026, 11, 30))
        self.assertIn("Livros concluídos: 1", resumo)
        self.assertIn("• Duna · Sem nota", resumo)


class TestFluxoDoBot(unittest.TestCase):
    def setUp(self):
        # A lógica do bot e dos clientes roda de verdade. Apenas as respostas HTTP são simuladas.
        self.telegram = Telegram("123:token-de-teste")
        self.api_telegram = Mock()
        self.api_telegram.request.return_value = resposta_http({"ok": True, "result": {}})
        self.telegram._sessao = self.api_telegram
        with patch("integracoes.Credentials"), patch("integracoes.AuthorizedSession") as sessao:
            self.planilha = Planilha("planilha-de-teste", "credencial-de-teste.json")
            self.api_sheets = sessao.return_value
        self.hoje = date(2026, 11, 26)

    def mensagem(self, texto: str, codigo: int = 101, chat_id: int = 42, enviado_em: datetime | None = None) -> None:
        atualizacao = evento(texto, codigo, chat_id, enviado_em)
        processar_evento(atualizacao, self.telegram, self.planilha, 42, self.hoje)

    def ultima_resposta(self) -> str:
        return self.api_telegram.request.call_args.kwargs["json"]["text"]

    def test_inicio_fim_e_consulta_do_resumo(self):
        em_leitura = ["101", "Duna", "2026-11-10"]
        concluida = em_leitura + ["2026-11-18", 5, "Gostei | recomendaria"]
        self.api_sheets.request.side_effect = [
            resposta_http({}), resposta_http({}),
            resposta_http({"values": [em_leitura]}),
            resposta_http({"values": [em_leitura]}), resposta_http({}),
            resposta_http({"values": [concluida]}),
        ]

        self.mensagem("/inicio Duna | 10/11/2026")
        self.assertIn("Código: 101", self.ultima_resposta())
        self.mensagem("/lendo", codigo=102)
        self.assertIn("101 · Duna", self.ultima_resposta())
        self.mensagem("/fim 101 | 18/11/2026 | 5 | Gostei | recomendaria", codigo=103)
        self.assertIn("Intervalo: 8", self.ultima_resposta())
        self.mensagem("/resumo 11/2026", codigo=104)
        self.assertIn("Gostei | recomendaria", self.ultima_resposta())

        gravacoes = [chamada for chamada in self.api_sheets.request.call_args_list if chamada.args[0] != "GET"]
        self.assertEqual([chamada.args[0] for chamada in gravacoes], ["POST", "PUT"])
        self.assertTrue(gravacoes[0].args[1].endswith(":append"))
        self.assertEqual(gravacoes[1].kwargs["params"], {"valueInputOption": "RAW"})
        valores = [["2026-11-18", 5, "Gostei | recomendaria", 8, "Concluído"]]
        self.assertEqual(gravacoes[1].kwargs["json"]["values"], valores)

    def test_mensagem_reentregue_reutiliza_o_registro(self):
        self.api_sheets.request.return_value = resposta_http({"values": [["101", "Duna", "2026-11-10"]]})
        self.mensagem("/inicio Duna | 10/11/2026")
        self.api_sheets.request.assert_called_once()
        self.assertEqual(self.api_sheets.request.call_args.args[0], "GET")
        self.assertIn("Código: 101", self.ultima_resposta())

    def test_inicio_repetido_devolve_codigo_da_leitura_em_andamento(self):
        original = ["101", "Duna, edição de bolso", "2026-11-10"]
        self.api_sheets.request.return_value = resposta_http({"values": [original]})

        self.mensagem("/inicio DUNA,  edição de bolso, 10/11/2026", codigo=102)

        self.api_sheets.request.assert_called_once()
        self.assertEqual(self.api_sheets.request.call_args.args[0], "GET")
        self.assertIn("Leitura já cadastrada: Duna, edição de bolso", self.ultima_resposta())
        self.assertIn("Código: 101", self.ultima_resposta())

    def test_inicio_permite_releitura_ou_outra_data_de_inicio(self):
        concluida = ["101", "Duna", "2026-11-10", "2026-11-18", 5, "Gostei"]
        em_outro_dia = ["102", "Duna", "2026-11-11"]
        self.api_sheets.request.side_effect = [
            resposta_http({"values": [concluida, em_outro_dia]}), resposta_http({}),
        ]

        self.mensagem("/inicio Duna, 10/11/2026", codigo=103)

        grava = self.api_sheets.request.call_args
        self.assertEqual(grava.args[0], "POST")
        self.assertEqual(grava.kwargs["json"]["values"][0][:3], ["103", "Duna", "2026-11-10"])

    def test_codigo_da_mensagem_reentregue_tem_prioridade(self):
        em_leitura = ["102", "Duna", "2026-11-10"]
        concluida = ["101", "Duna", "2026-11-10", "2026-11-18", 5, "Gostei"]
        self.api_sheets.request.return_value = resposta_http({"values": [em_leitura, concluida]})

        self.mensagem("/inicio Duna, 10/11/2026", codigo=101)

        self.api_sheets.request.assert_called_once()
        self.assertEqual(self.api_sheets.request.call_args.args[0], "GET")
        self.assertIn("Código: 101", self.ultima_resposta())

    def test_inicio_aceita_virgula_e_preserva_o_titulo(self):
        exemplos = [
            ("/inicio Depois daquele verão, hoje", "Depois daquele verão"),
            ("/inicio Duna, edição de bolso | hoje", "Duna, edição de bolso"),
        ]
        for comando, titulo in exemplos:
            with self.subTest(comando=comando):
                self.api_sheets.request.side_effect = [resposta_http({}), resposta_http({})]
                self.mensagem(comando)
                gravacao = self.api_sheets.request.call_args
                self.assertEqual(gravacao.args[0], "POST")
                self.assertEqual(gravacao.kwargs["json"]["values"][0][:3], ["101", titulo, "2026-11-26"])
                self.assertIn(f"Em leitura: {titulo}", self.ultima_resposta())

    def test_resumo_longo_envia_todos_os_livros_em_partes(self):
        titulos = [f"Livro {numero:02d} " + "á" * 90 for numero in range(50)]
        linhas = [
            [str(numero), titulo, "2026-11-01", "2026-11-26", 5, "Gostei"]
            for numero, titulo in enumerate(titulos)
        ]
        self.api_sheets.request.return_value = resposta_http({"values": linhas})

        self.mensagem("/resumo")

        mensagens = [chamada.kwargs["json"]["text"] for chamada in self.api_telegram.request.call_args_list]
        self.assertGreater(len(mensagens), 1)
        self.assertTrue(all(len(mensagem) <= LIMITE_MENSAGEM_TELEGRAM for mensagem in mensagens))
        itens = [linha for mensagem in mensagens for linha in mensagem.splitlines() if linha.startswith("• ")]
        self.assertEqual(itens, [f"• {titulo} · 5/5" for titulo in titulos])

    def test_lidos_lista_meses_diferentes_com_nota_e_termino(self):
        linhas = [
            ["101", "Duna", "2026-10-10", "2026-10-18", 4, "Gostei"],
            ["102", "Em andamento", "2026-11-20"],
            ["103", "Outro livro", "2026-11-10", "2026-11-26", 5, "Recomendo"],
        ]
        self.api_sheets.request.return_value = resposta_http({"values": linhas})

        self.mensagem("/lidos")

        resposta = self.ultima_resposta().splitlines()
        self.assertEqual(resposta[0], "Livros concluídos: 2")
        self.assertEqual(resposta[2:], ["• Outro livro · 5/5 · 26/11/2026", "• Duna · 4/5 · 18/10/2026"])
        self.api_sheets.request.assert_called_once()
        self.assertEqual(self.api_sheets.request.call_args.args[0], "GET")

    def test_bot_confirma_um_comando_antes_de_buscar_o_seguinte(self):
        self.api_sheets.request.return_value = resposta_http({})
        self.api_telegram.request.side_effect = [
            resposta_http({"ok": True, "result": [evento("/lendo")]}),
            resposta_http({"ok": True, "result": {}}),
            KeyboardInterrupt(),
        ]

        with patch("main.retrospectiva_mensal"), self.assertRaises(KeyboardInterrupt):
            executar(self.telegram, self.planilha, 42)

        chamadas = self.api_telegram.request.call_args_list
        self.assertTrue(chamadas[0].args[1].endswith("/getUpdates"))
        self.assertTrue(chamadas[1].args[1].endswith("/sendMessage"))
        self.assertTrue(chamadas[2].args[1].endswith("/getUpdates"))
        self.assertEqual(chamadas[0].kwargs["json"]["limit"], 1)
        self.assertEqual(chamadas[2].kwargs["json"]["offset"], 202)

    def test_conclusao_reentregue_confirma_sem_regravar(self):
        linha = ["101", "Duna", "2026-11-10", "2026-11-18", "5", "Gostei"]
        self.api_sheets.request.return_value = resposta_http({"values": [linha]})
        self.mensagem("/fim 101 | 18/11/2026 | 5 | Gostei")
        self.api_sheets.request.assert_called_once()
        self.assertEqual(self.api_sheets.request.call_args.args[0], "GET")
        self.assertIn("Concluído: Duna", self.ultima_resposta())

    def test_data_invertida_gera_orientacao_sem_gravar(self):
        self.api_sheets.request.return_value = resposta_http({"values": [["101", "Duna", "2026-11-10"]]})
        self.mensagem("/fim 101 | 09/11/2026 | 5 | Gostei")
        self.api_sheets.request.assert_called_once()
        self.assertEqual(self.api_sheets.request.call_args.args[0], "GET")
        self.assertIn("posterior", self.ultima_resposta())

    def test_hoje_usa_data_de_envio_em_sao_paulo_ate_na_reentrega(self):
        # Em São Paulo, o envio de 27/11 às 02h55 UTC ainda ocorreu no dia 26.
        enviado_em = datetime(2026, 11, 27, 2, 55, tzinfo=timezone.utc)
        self.hoje = date(2026, 11, 27)
        em_leitura = ["101", "Duna, edição de bolso", "2026-11-26"]
        concluida = em_leitura + ["2026-11-26", 5, "Gostei, recomendo"]
        self.api_sheets.request.side_effect = [
            resposta_http({}), resposta_http({}),
            resposta_http({"values": [em_leitura]}), resposta_http({}),
            resposta_http({"values": [concluida]}),
        ]

        self.mensagem("/inicio Duna, edição de bolso, Hoje", enviado_em=enviado_em)
        self.assertIn("Início: 26/11/2026", self.ultima_resposta())
        comando_fim = "/fim 101, hoje, 5, Gostei, recomendo"
        self.mensagem(comando_fim, codigo=102, enviado_em=enviado_em)
        self.assertIn("Intervalo: 0", self.ultima_resposta())
        self.hoje = date(2026, 11, 28)
        self.mensagem(comando_fim, codigo=102, enviado_em=enviado_em)
        self.assertIn("Concluído: Duna", self.ultima_resposta())

        gravacoes = [chamada for chamada in self.api_sheets.request.call_args_list if chamada.args[0] != "GET"]
        self.assertEqual([chamada.args[0] for chamada in gravacoes], ["POST", "PUT"])
        self.assertEqual(gravacoes[0].kwargs["json"]["values"][0][2], "2026-11-26")
        self.assertEqual(gravacoes[0].kwargs["json"]["values"][0][1], "Duna, edição de bolso")
        self.assertEqual(gravacoes[1].kwargs["json"]["values"][0][0], "2026-11-26")
        self.assertEqual(gravacoes[1].kwargs["json"]["values"][0][2], "Gostei, recomendo")

    def test_editar_grava_as_celulas_dos_campos_informados(self):
        concluida = ["101", "Duna", "2026-11-10", "2026-11-18", 5, "Gostei"]
        exemplos = [
            ("/editar 101 | 4 |", "E3", [4], "Nota: 4/5"),
            ("/editar 101, 4,", "E3", [4], "Nota: 4/5"),
            ("/editar 101 | | Indico | a quem gosta de ficção", "F3", ["Indico | a quem gosta de ficção"], "Opinião: Indico"),
            ("/editar 101, , Gostei, especialmente do final", "F3", ["Gostei, especialmente do final"], "Opinião: Gostei"),
            ("/editar 101 | 3 | Nova opinião", "E3:F3", [3, "Nova opinião"], "Opinião: Nova opinião"),
        ]
        for comando, intervalo, valores, confirmado in exemplos:
            with self.subTest(comando=comando):
                self.api_sheets.request.reset_mock()
                self.api_sheets.request.side_effect = [resposta_http({"values": [[], concluida]}), resposta_http({})]
                self.mensagem(comando, codigo=105)
                self.assertEqual(self.api_sheets.request.call_count, 2)
                gravacao = self.api_sheets.request.call_args
                self.assertEqual(gravacao.args[0], "PUT")
                self.assertTrue(unquote(gravacao.args[1]).endswith(f"Leituras!{intervalo}"))
                self.assertEqual(gravacao.kwargs["json"]["values"], [valores])
                self.assertIn(confirmado, self.ultima_resposta())

    def test_editar_rejeita_campos_invalidos_e_leituras_em_andamento(self):
        em_leitura = ["101", "Duna", "2026-11-10"]
        concluida = em_leitura + ["2026-11-18", 5, "Gostei"]
        exemplos = [
            ("/editar 101 | 4 |", em_leitura, "Conclua a leitura"),
            ("/editar 101 | 6 |", concluida, "de 1 a 5"),
            ("/editar 101 | |", concluida, "nova nota ou opinião"),
        ]
        for comando, linha, aviso in exemplos:
            with self.subTest(comando=comando):
                self.api_sheets.request.reset_mock()
                self.api_sheets.request.return_value = resposta_http({"values": [linha]})
                self.mensagem(comando, codigo=105)
                self.api_sheets.request.assert_called_once()
                self.assertEqual(self.api_sheets.request.call_args.args[0], "GET")
                self.assertIn(aviso, self.ultima_resposta())

    def test_edicao_reentregue_confirma_sem_regravar(self):
        concluida = ["101", "Duna", "2026-11-10", "2026-11-18", 4, "Gostei"]
        self.api_sheets.request.return_value = resposta_http({"values": [concluida]})
        self.mensagem("/editar 101 | 4 |", codigo=105)
        self.api_sheets.request.assert_called_once()
        self.assertEqual(self.api_sheets.request.call_args.args[0], "GET")
        self.assertIn("Nota: 4/5", self.ultima_resposta())

    def test_chat_nao_configurado_e_ignorado(self):
        self.mensagem("/inicio Duna | 10/11/2026", chat_id=43)
        self.api_sheets.request.assert_not_called()
        self.api_telegram.request.assert_not_called()

    def test_falha_na_gravacao_impede_confirmacao(self):
        self.api_sheets.request.side_effect = [resposta_http({}), resposta_http({}, status=503)]
        with self.assertRaisesRegex(ErroIntegracao, "HTTP 503"):
            self.mensagem("/inicio Duna | 10/11/2026")
        self.api_telegram.request.assert_not_called()

    def test_timeout_do_telegram_oculta_token(self):
        self.api_telegram.request.side_effect = requests.Timeout("URL inclui token-de-teste")
        with self.assertRaisesRegex(ErroIntegracao, "tempo limite") as erro:
            self.telegram.receber()
        self.assertNotIn("token-de-teste", str(erro.exception))

    def test_retrospectiva_na_virada_do_ano_nao_repete_mes_verificado(self):
        dezembro = ["101", "Duna", "2026-12-10", "2026-12-18", 5, "Gostei"]
        self.api_sheets.request.side_effect = [
            resposta_http({}), resposta_http({"values": [dezembro]}),
            resposta_http({}), resposta_http({"values": [["2026-12"]]}),
        ]
        retrospectiva_mensal(self.telegram, self.planilha, 42, date(2027, 1, 1))
        retrospectiva_mensal(self.telegram, self.planilha, 42, date(2027, 1, 5))
        self.api_telegram.request.assert_called_once()
        self.assertIn("12/2026", self.ultima_resposta())
        gravacao = self.api_sheets.request.call_args_list[2]
        self.assertEqual(gravacao.kwargs["json"]["values"], [["2026-12"]])


if __name__ == "__main__":
    unittest.main()
