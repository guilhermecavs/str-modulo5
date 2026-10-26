"""Contrato de Pacotes v1.x: cabeçalho comum, NDJSON, validação e numeração (seq).

Regras implementadas (seção 3.1/3.2 do contrato):
  * objeto JSON plano (sem objetos aninhados; listas de escalares são permitidas), UTF-8, uma linha + '\\n';
  * cabeçalho obrigatório: tipo, versao, modulo, idOrigem, seq, ts;
  * JSON inválido -> ErroPacote (o chamador descarta e registra em log);
  * tipo desconhecido ou campo desconhecido -> não é erro: o pacote passa e quem consome ignora.
"""
from __future__ import annotations

import json
import re
import threading
import time
from dataclasses import dataclass, field
from numbers import Real

HEARTBEAT = "1/1"
EVENTO_GEO = "103/1"
ALARME_CEP = "103/2"

REGRA_R1 = "R1_CONCENTRACAO"
REGRA_R2 = "R2_RESTABELECIMENTO"
REGRA_R3 = "R3_CAUSA_RAIZ_TOPOLOGIA"

_RE_TIPO = re.compile(r"^\d{1,4}/\d{1,4}$")

# Tipos de campo: "int" exclui bool; "num" aceita int ou float (sem bool).
CABECALHO: dict[str, str] = {
    "tipo": "str",
    "versao": "int",
    "modulo": "str",
    "idOrigem": "int",
    "seq": "int",
    "ts": "int",
}


@dataclass(frozen=True)
class Esquema:
    obrigatorios: dict[str, str]
    opcionais: dict[str, str] = field(default_factory=dict)


ESQUEMAS: dict[str, Esquema] = {
    HEARTBEAT: Esquema({}, {"intervaloMs": "int"}),
    EVENTO_GEO: Esquema(
        {"idEvento": "str", "codigoEvento": "int", "idCasa": "int", "quadra": "str", "lat": "num", "lon": "num"},
        {"idTransformador": "str", "idAlimentador": "str"},
    ),
    ALARME_CEP: Esquema(
        {
            "idAlarme": "str", "regra": "str", "codigoEvento": "int", "quantidadeEventos": "int",
            "casasAfetadas": "list[int]", "latCentro": "num", "lonCentro": "num", "raioM": "num",
            "tsInicio": "int", "tsFim": "int",
        },
        {
            "quadra": "str", "idAlarmeOrigem": "str", "duracaoMs": "int",
            "idTransformador": "str", "idAlimentador": "str", "nivelCausa": "str", "idCausa": "str",
            "alarmesFilhos": "list[str]",
        },
    ),
}


class ErroPacote(ValueError):
    """Pacote inválido: deve ser descartado e registrado em log."""


def _confere(valor, tipo: str) -> bool:
    if tipo == "str":
        return isinstance(valor, str)
    if tipo == "int":
        return isinstance(valor, int) and not isinstance(valor, bool)
    if tipo == "num":
        return isinstance(valor, Real) and not isinstance(valor, bool)
    if tipo == "list[int]":
        return isinstance(valor, list) and all(isinstance(v, int) and not isinstance(v, bool) for v in valor)
    if tipo == "list[str]":
        return isinstance(valor, list) and all(isinstance(v, str) for v in valor)
    raise AssertionError(tipo)


def validar(p: dict) -> dict:
    """Valida um pacote já convertido de JSON. Devolve o próprio dict ou levanta ErroPacote."""
    if not isinstance(p, dict):
        raise ErroPacote("pacote não é objeto JSON")
    for k, v in p.items():
        if isinstance(v, dict):
            raise ErroPacote(f"objeto aninhado no campo {k!r} (contrato exige JSON plano)")
        if isinstance(v, list) and any(isinstance(x, (dict, list)) for x in v):
            raise ErroPacote(f"lista com objeto/lista no campo {k!r}")
    for nome, tipo in CABECALHO.items():
        if nome not in p:
            raise ErroPacote(f"cabeçalho sem o campo {nome!r}")
        if not _confere(p[nome], tipo):
            raise ErroPacote(f"campo de cabeçalho {nome!r} com tipo inválido")
    if not _RE_TIPO.match(p["tipo"]):
        raise ErroPacote(f"tipo mal formado: {p['tipo']!r}")
    if p["seq"] < 0 or p["ts"] < 0:
        raise ErroPacote("seq/ts negativos")
    esquema = ESQUEMAS.get(p["tipo"])
    if esquema is None:
        return p  # tipo desconhecido: válido, mas será ignorado por quem consome
    for nome, tipo in esquema.obrigatorios.items():
        if nome not in p:
            raise ErroPacote(f"{p['tipo']} sem o campo obrigatório {nome!r}")
        if not _confere(p[nome], tipo):
            raise ErroPacote(f"{p['tipo']}: campo {nome!r} com tipo inválido")
    for nome, tipo in esquema.opcionais.items():
        if nome in p and p[nome] is not None and not _confere(p[nome], tipo):
            raise ErroPacote(f"{p['tipo']}: campo opcional {nome!r} com tipo inválido")
    if p["tipo"] == EVENTO_GEO:
        if not (-90.0 <= p["lat"] <= 90.0 and -180.0 <= p["lon"] <= 180.0):
            raise ErroPacote("coordenadas fora do intervalo WGS84")
    return p


def decodificar(linha: bytes | str) -> dict:
    """Uma linha NDJSON -> dict validado. Levanta ErroPacote se inválido."""
    try:
        if isinstance(linha, bytes):
            linha = linha.decode("utf-8")
        p = json.loads(linha)
    except (UnicodeDecodeError, json.JSONDecodeError) as e:
        raise ErroPacote(f"JSON inválido: {e}") from None
    return validar(p)


def codificar(p: dict) -> bytes:
    """dict -> uma linha NDJSON em UTF-8 terminada em '\\n' (sem quebras internas)."""
    return json.dumps(p, ensure_ascii=False, separators=(",", ":")).encode("utf-8") + b"\n"


def agora_ms() -> int:
    return time.time_ns() // 1_000_000


class Carimbador:
    """Monta pacotes de um emissor: cabeçalho comum + seq crescente.

    O seq é atribuído no momento do envio (carimbar), não na criação, para que a ordem
    dos seq no fio seja sempre crescente mesmo com heartbeats intercalados por outra thread.
    Assim, uma lacuna de seq no receptor significa de fato pacote perdido.
    """

    def __init__(self, modulo: str, id_origem: int = 1, versao: int = 1):
        self.modulo = modulo
        self.id_origem = id_origem
        self.versao = versao
        self._seq = 0
        self._trava = threading.Lock()

    def novo(self, tipo: str, ts: int | None = None, **campos) -> dict:
        """Pacote sem seq (seq=None). ts = instante de geração."""
        p = {"tipo": tipo, "versao": self.versao, "modulo": self.modulo, "idOrigem": self.id_origem,
             "seq": None, "ts": agora_ms() if ts is None else ts}
        p.update(campos)
        return p

    def carimbar(self, p: dict) -> dict:
        with self._trava:
            self._seq += 1
            p["seq"] = self._seq
        return p

    def heartbeat(self, intervalo_ms: int) -> dict:
        return self.carimbar(self.novo(HEARTBEAT, intervaloMs=intervalo_ms))

    @property
    def ultimo_seq(self) -> int:
        return self._seq


@dataclass
class EstadoSeq:
    ultimo: int = 0
    recebidos: int = 0
    perdidos: int = 0
    fora_de_ordem: int = 0
    reinicios: int = 0


class RastreadorSeq:
    """Detecta lacunas de seq por emissor (modulo, idOrigem): lacuna = pacotes perdidos."""

    def __init__(self):
        self.emissores: dict[tuple[str, int], EstadoSeq] = {}
        self._trava = threading.Lock()

    def registrar(self, modulo: str, id_origem: int, seq: int) -> int:
        """Registra um seq. Devolve quantos pacotes foram perdidos antes dele (0 se nenhum)."""
        with self._trava:
            e = self.emissores.setdefault((modulo, id_origem), EstadoSeq())
            e.recebidos += 1
            if e.ultimo == 0 or seq == e.ultimo + 1:
                # primeiro pacote visto deste emissor: não sabemos o que veio antes, não conta perda
                e.ultimo = seq
                return 0
            if seq > e.ultimo + 1:
                perdidos = seq - e.ultimo - 1
                e.perdidos += perdidos
                e.ultimo = seq
                return perdidos
            if seq == 1 or seq < e.ultimo // 2:
                # emissor reiniciou (seq voltou para o começo): não conta como perda
                e.reinicios += 1
                e.ultimo = seq
                return 0
            e.fora_de_ordem += 1  # duplicado ou atrasado
            return 0

    def total_perdidos(self) -> int:
        with self._trava:
            return sum(e.perdidos for e in self.emissores.values())

    def resumo(self) -> dict:
        with self._trava:
            return {f"{m}#{i}": vars(e).copy() for (m, i), e in self.emissores.items()}
