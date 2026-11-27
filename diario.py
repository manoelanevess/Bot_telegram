from dataclasses import dataclass, replace
from datetime import date, datetime
from statistics import mean


@dataclass(frozen=True)
class Leitura:
    """Um registro de leitura e, quando concluído, sua avaliação pessoal."""

    codigo: str
    titulo: str
    inicio: date
    fim: date | None = None
    nota: int | None = None
    opiniao: str = ""

    @property
    def dias(self) -> int | None:
        # A subtração de datas considera viradas de mês, ano e anos bissextos.
        if self.fim is None:
            return None
        return (self.fim - self.inicio).days

    @property
    def nota_exibida(self) -> str:
        return "Sem nota" if self.nota is None else f"{self.nota}/5"


def ler_data(texto: str, hoje: date | None = None) -> date:
    """Converte a data digitada ou usa a referência fornecida para o atalho hoje."""
    if hoje is not None and texto.casefold() == "hoje":
        return hoje
    try:
        return datetime.strptime(texto, "%d/%m/%Y").date()
    except ValueError:
        formatos = "DD/MM/AAAA ou use hoje" if hoje is not None else "DD/MM/AAAA"
        raise ValueError(f"Informe uma data válida no formato {formatos}.") from None


def ler_nota(nota: str) -> int:
    """Converte a nota digitada para um inteiro da escala do diário."""
    if nota not in ("1", "2", "3", "4", "5"):
        raise ValueError("A nota deve ser um número inteiro de 1 a 5.")
    return int(nota)


def validar_opiniao(opiniao: str) -> None:
    """Valida o tamanho do texto recebido."""
    if not opiniao or len(opiniao) > 1000:
        raise ValueError("Escreva uma opinião de 1 a 1.000 caracteres.")


def finalizar(leitura: Leitura, fim: date, nota: str, opiniao: str) -> Leitura:
    """Valida a avaliação e devolve o registro de leitura concluída."""
    if fim < leitura.inicio:
        raise ValueError("A data de término precisa ser igual ou posterior à data de início.")
    nota_validada = ler_nota(nota)
    validar_opiniao(opiniao)
    return replace(leitura, fim=fim, nota=nota_validada, opiniao=opiniao)


def revisar_avaliacao(leitura: Leitura, nota: str, opiniao: str) -> Leitura:
    """Aplica os campos preenchidos à avaliação de uma leitura concluída."""
    if leitura.fim is None:
        raise ValueError("Conclua a leitura com /fim antes de editar a avaliação.")
    if not nota and not opiniao:
        raise ValueError("Informe uma nova nota ou opinião para atualizar a avaliação.")

    nova_nota = ler_nota(nota) if nota else leitura.nota
    if opiniao:
        validar_opiniao(opiniao)
    return replace(leitura, nota=nova_nota, opiniao=opiniao or leitura.opiniao)


def leituras_concluidas(leituras: list[Leitura], mes: date | None = None) -> list[Leitura]:
    """Seleciona leituras concluídas e coloca as mais recentes primeiro."""
    concluidas = [
        leitura for leitura in leituras
        if leitura.fim is not None
        and (mes is None or (leitura.fim.year, leitura.fim.month) == (mes.year, mes.month))
    ]
    return sorted(concluidas, key=lambda leitura: leitura.fim, reverse=True)


def listar_lidos(leituras: list[Leitura]) -> str:
    """Exibe o histórico completo com a nota e a data de término de cada livro."""
    concluidas = leituras_concluidas(leituras)
    if not concluidas:
        return "Nenhum livro concluído. Use /fim quando terminar uma leitura."

    linhas = [f"Livros concluídos: {len(concluidas)}", ""]
    for leitura in concluidas:
        linhas.append(f"• {leitura.titulo} · {leitura.nota_exibida} · {leitura.fim:%d/%m/%Y}")
    return "\n".join(linhas)


def resumo_do_mes(leituras: list[Leitura], mes: date) -> str | None:
    """Lista as leituras concluídas no mês e resume as suas avaliações."""
    concluidas = leituras_concluidas(leituras, mes)
    if not concluidas:
        return None

    linhas = [f"Diário de leitura · {mes:%m/%Y}", f"Livros concluídos: {len(concluidas)}"]
    avaliadas = [leitura for leitura in concluidas if leitura.nota is not None]
    if avaliadas:
        # Em caso de empate na nota, o destaque vai para o livro concluído mais recentemente.
        melhor = max(avaliadas, key=lambda leitura: (leitura.nota, leitura.fim))
        media = f"{mean(leitura.nota for leitura in avaliadas):.1f}".replace(".", ",")
        linhas.extend([
            f"Nota média: {media}/5",
            f"Maior nota: {melhor.titulo} ({melhor.nota_exibida})",
            f"Sua opinião: {melhor.opiniao}",
        ])

    linhas.extend(["", "Livros e notas"])
    for leitura in concluidas:
        linhas.append(f"• {leitura.titulo} · {leitura.nota_exibida}")
    return "\n".join(linhas)
