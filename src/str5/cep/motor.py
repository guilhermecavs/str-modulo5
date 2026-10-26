"""Motor CEP do 5a, implementado à mão (sem Esper/Flink/Siddhi).

Modelo
------
* Estado por casa: o código atual (≠ 0) e o instante da última confirmação.
* Grupo = (área, codigoEvento): conjunto das casas daquela área que estão com aquele código
  DENTRO DA JANELA DESLIZANTE (última confirmação há menos de `janela_ms`).
* Expiração: um OrderedDict global com as casas afetadas em ordem de última confirmação.
  A varredura só olha a cabeça da fila: custo O(expiradas), não O(casas).
* Cada operação (entrada, saída, expiração) é O(1) amortizado e atualiza contadores
  incrementais do grupo (n, soma de lat/lon, casas do alarme ainda afetadas). O único passo O(n)
  é o cálculo do raio, feito apenas quando um 103/2 é emitido (n = casas de uma área).

Regras
------
R1_CONCENTRACAO   grupo sem alarme e condição satisfeita -> abre alarme (idAlarme novo).
                  absoluto:     n >= n_min
                  proporcional: n >= n_min  e  n / N_area >= p_min
                  [v1.1 alarme_cresce] casa nova no grupo com alarme -> reenvia o MESMO idAlarme
                  (agregado: no máximo 1 reenvio a cada `atualizacao_min_ms`).
R2_RESTABELECIMENTO fração das casas do alarme que já não estão afetadas >= p_restabelecimento
                  -> encerra; [v1.1 fim_alarme] emite 103/2 com idAlarme próprio, codigoEvento 0,
                  idAlarmeOrigem e duracaoMs. Casa "não afetada" = mandou 0 (v1.1) ou expirou na janela.

O motor não usa relógio nem rede: recebe `agora_ms` e devolve os alarmes por callback.
Isso o torna determinístico e testável.
"""
from __future__ import annotations

import itertools
import logging
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Callable

from str5.cidade import distancia_m
from str5.contrato import pacotes as pk
from str5.contrato.codigos import NORMAL
from str5.log import evento, obter

# emitir(campos_do_103_2, instante_perf_do_gatilho_ou_None)
Emitir = Callable[[dict, "float | None"], None]


@dataclass
class Alarme:
    id: str
    codigo: int
    area: str
    casas: dict[int, tuple[float, float]] = field(default_factory=dict)  # acumuladas (nunca saem)
    ainda_afetadas: int = 0
    eventos: int = 0
    ts_inicio: int = 0
    ts_fim: int = 0
    aberto_ms: int = 0
    ultimo_envio_ms: int = 0
    pendente: bool = False
    soma_lat: float = 0.0
    soma_lon: float = 0.0

    def incluir(self, id_casa: int, lat: float, lon: float) -> None:
        self.casas[id_casa] = (lat, lon)
        self.soma_lat += lat
        self.soma_lon += lon


@dataclass
class Grupo:
    area: str
    codigo: int
    casas: dict[int, tuple[float, float]] = field(default_factory=dict)  # afetadas na janela
    eventos: int = 0          # 103/1 recebidos neste episódio
    ts_inicio: int = 0
    ts_fim: int = 0
    alarme: Alarme | None = None


@dataclass
class CasaAfetada:
    grupo: tuple[str, int]
    ultimo_ms: int


class MotorCEP:
    def __init__(self, cfg, emitir: Emitir, populacao: Callable[[str], int | None] | None = None,
                 prefixo_id: str = "5a"):
        c = cfg.caminho("cep")
        ext = cfg.caminho("contrato.extensoes_v11")
        fator = float(cfg.caminho("tempo.fator_aceleracao"))
        self.atributo_area = c["area"]
        self.janela_ms = c["janela_ms"] / fator
        self.modo = c["r1"]["modo"]
        if self.modo not in ("absoluto", "proporcional"):
            raise ValueError(f"cep.r1.modo inválido: {self.modo}")
        self.n_min = int(c["r1"]["n_min"])
        self.p_min = float(c["r1"]["p_min"])
        self.p_restab = float(c["r2"]["p_restabelecimento"])
        self.atualizacao_min_ms = c["atualizacao_min_ms"] / fator
        self.cresce = bool(ext["alarme_cresce"])
        self.fim = bool(ext["fim_alarme"])
        self.emitir = emitir
        self.populacao = populacao or (lambda area: None)
        self.prefixo_id = prefixo_id  # o serviço inclui um id da execução: idAlarme único mesmo após reinício
        self.log = obter("cep.motor")
        self.grupos: dict[tuple[str, int], Grupo] = {}
        self.afetadas: OrderedDict[int, CasaAfetada] = OrderedDict()   # ordem = última confirmação
        self._ids = itertools.count(1)
        self._codigos_desconhecidos: set[int] = set()
        self._areas_sem_populacao: set[str] = set()
        self.codigos_conhecidos: set[int] | None = None
        self.topologia = None  # R3 (TopologiaCEP), ligado pelo serviço quando há base com hierarquia
        # contadores
        self.processados = 0
        self.ignorados_sem_area = 0
        self.alarmes_abertos = 0
        self.alarmes_atualizados = 0
        self.alarmes_encerrados = 0
        self.expiradas = 0

    # ------------------------------------------------------------------ entrada
    def processar(self, p: dict, agora_ms: int, t_perf: float | None = None) -> None:
        """Um 103/1 validado."""
        self.processados += 1
        area = p.get(self.atributo_area)
        if not area:
            self.ignorados_sem_area += 1
            return
        codigo = p["codigoEvento"]
        if self.codigos_conhecidos is not None and codigo not in self.codigos_conhecidos \
                and codigo not in self._codigos_desconhecidos:
            self._codigos_desconhecidos.add(codigo)
            evento(self.log, "codigo_desconhecido_tratado_como_generico", logging.WARNING, codigo=codigo)
        id_casa = p["idCasa"]
        atual = self.afetadas.get(id_casa)
        chave = (area, codigo)
        if atual is not None and atual.grupo != chave:
            self._remover(id_casa, atual, agora_ms, p["ts"], t_perf)  # mudou de código (ou de área)
            atual = None
        if codigo == NORMAL:
            return  # restabelecimento explícito (v1.1): a remoção acima já fez tudo
        g = self.grupos.get(chave)
        if g is None:
            g = self.grupos[chave] = Grupo(area, codigo, ts_inicio=p["ts"])
        g.eventos += 1
        g.ts_fim = max(g.ts_fim, p["ts"])
        if atual is None:
            self.afetadas[id_casa] = CasaAfetada(chave, agora_ms)
            g.casas[id_casa] = (p["lat"], p["lon"])
            if self.topologia is not None:
                self.topologia.entrou(id_casa, codigo, p.get("idTransformador"))
            if g.alarme is not None:
                self._casa_entrou_no_alarme(g.alarme, id_casa, p["lat"], p["lon"])
        else:
            atual.ultimo_ms = agora_ms
            self.afetadas.move_to_end(id_casa)
        if g.alarme is not None:
            g.alarme.eventos += 1
            g.alarme.ts_fim = max(g.alarme.ts_fim, p["ts"])
            self._talvez_reenviar(g, agora_ms)
        else:
            self._avaliar_abertura(g, agora_ms, t_perf)

    def tick(self, agora_ms: int) -> None:
        """Chamado periodicamente: expira casas fora da janela e envia reenvios agregados."""
        limite = agora_ms - self.janela_ms
        while self.afetadas:
            id_casa, casa = next(iter(self.afetadas.items()))
            if casa.ultimo_ms >= limite:
                break
            self.expiradas += 1
            self._remover(id_casa, casa, agora_ms, None, None)
        if self.cresce:
            for g in list(self.grupos.values()):
                if g.alarme is not None and g.alarme.pendente:
                    self._talvez_reenviar(g, agora_ms)
        if self.topologia is not None:
            self.topologia.tick(agora_ms)

    # ------------------------------------------------------------------ regras
    def condicao_r1(self, n: int, area: str) -> bool:
        if n < self.n_min:
            return False
        if self.modo == "absoluto":
            return True
        total = self.populacao(area)
        if not total:
            if area not in self._areas_sem_populacao:
                self._areas_sem_populacao.add(area)
                evento(self.log, "area_sem_populacao_usando_absoluto", logging.WARNING, area=area)
            return True
        return n / max(total, n) >= self.p_min

    def _avaliar_abertura(self, g: Grupo, agora_ms: int, t_perf: float | None) -> None:
        if not self.condicao_r1(len(g.casas), g.area):
            return
        a = Alarme(f"{self.prefixo_id}-{next(self._ids)}", g.codigo, g.area, eventos=g.eventos,
                   ts_inicio=g.ts_inicio, ts_fim=g.ts_fim, aberto_ms=agora_ms)
        for id_casa, (lat, lon) in g.casas.items():
            a.incluir(id_casa, lat, lon)
        a.ainda_afetadas = len(g.casas)
        g.alarme = a
        self.alarmes_abertos += 1
        self._enviar_r1(a, agora_ms, t_perf)
        evento(self.log, "alarme_aberto", idAlarme=a.id, area=g.area, codigo=g.codigo, casas=len(a.casas),
               populacao=self.populacao(g.area))

    def _casa_entrou_no_alarme(self, a: Alarme, id_casa: int, lat: float, lon: float) -> None:
        if id_casa not in a.casas:
            a.incluir(id_casa, lat, lon)
            a.pendente = True
        a.ainda_afetadas += 1

    def _talvez_reenviar(self, g: Grupo, agora_ms: int) -> None:
        a = g.alarme
        if self.cresce and a.pendente and agora_ms - a.ultimo_envio_ms >= self.atualizacao_min_ms:
            self.alarmes_atualizados += 1
            self._enviar_r1(a, agora_ms, None)

    def _remover(self, id_casa: int, casa: CasaAfetada, agora_ms: int, ts: int | None, t_perf: float | None) -> None:
        """Casa deixou de estar afetada no grupo (voltou ao normal, mudou de código ou expirou)."""
        self.afetadas.pop(id_casa, None)
        if self.topologia is not None:
            self.topologia.saiu(id_casa, casa.grupo[1])
        g = self.grupos.get(casa.grupo)
        if g is None:
            return
        g.casas.pop(id_casa, None)
        a = g.alarme
        if a is not None and id_casa in a.casas:
            a.ainda_afetadas -= 1
            restabelecidas = len(a.casas) - a.ainda_afetadas
            if restabelecidas / len(a.casas) >= self.p_restab:
                self._encerrar(g, agora_ms, ts, t_perf)
        if not g.casas and g.alarme is None:
            del self.grupos[casa.grupo]  # memória limitada: grupo vazio e sem alarme some

    def _encerrar(self, g: Grupo, agora_ms: int, ts: int | None, t_perf: float | None) -> None:
        a = g.alarme
        g.alarme = None
        self.alarmes_encerrados += 1
        # casas que ainda restam no grupo começam um episódio novo (podem reabrir se a condição voltar)
        g.eventos = len(g.casas)
        g.ts_inicio = ts or pk.agora_ms()
        ts_fim = ts if ts is not None else pk.agora_ms()
        evento(self.log, "alarme_encerrado", idAlarme=a.id, area=a.area, duracao_ms=ts_fim - a.ts_inicio,
               emitido=self.fim)
        if not self.fim:
            return
        lat, lon, raio = self._geometria(a)
        campos = {
            "idAlarme": f"{self.prefixo_id}-{next(self._ids)}", "regra": pk.REGRA_R2, "codigoEvento": NORMAL,
            "quantidadeEventos": len(a.casas) - a.ainda_afetadas, "casasAfetadas": sorted(a.casas),
            "latCentro": lat, "lonCentro": lon, "raioM": raio, "tsInicio": a.ts_inicio, "tsFim": ts_fim,
            "idAlarmeOrigem": a.id, "duracaoMs": max(0, ts_fim - a.ts_inicio),
            self._campo_area(): a.area,
        }
        self.emitir(campos, t_perf)

    # ------------------------------------------------------------------ saída
    def _campo_area(self) -> str:
        return self.atributo_area  # "quadra" | "idTransformador" | "idAlimentador" (todos campos do 103/2)

    @staticmethod
    def _geometria(a: Alarme) -> tuple[float, float, float]:
        n = len(a.casas)
        lat, lon = a.soma_lat / n, a.soma_lon / n
        raio = max(distancia_m(lat, lon, la, lo) for la, lo in a.casas.values())
        return round(lat, 7), round(lon, 7), round(raio, 1)

    def _enviar_r1(self, a: Alarme, agora_ms: int, t_perf: float | None) -> None:
        a.pendente = False
        a.ultimo_envio_ms = agora_ms
        lat, lon, raio = self._geometria(a)
        campos = {
            "idAlarme": a.id, "regra": pk.REGRA_R1, "codigoEvento": a.codigo, "quantidadeEventos": a.eventos,
            "casasAfetadas": sorted(a.casas), "latCentro": lat, "lonCentro": lon, "raioM": raio,
            "tsInicio": a.ts_inicio, "tsFim": a.ts_fim, self._campo_area(): a.area,
        }
        self.emitir(campos, t_perf)

    # ------------------------------------------------------------------ inspeção
    def alarmes_ativos(self) -> list[Alarme]:
        return [g.alarme for g in self.grupos.values() if g.alarme is not None]

    def resumo(self) -> dict:
        return {"processados": self.processados, "casas_afetadas_janela": len(self.afetadas),
                "grupos": len(self.grupos), "alarmes_ativos": len(self.alarmes_ativos()),
                "abertos": self.alarmes_abertos, "atualizados": self.alarmes_atualizados,
                "encerrados": self.alarmes_encerrados, "expiradas": self.expiradas,
                "ignorados_sem_area": self.ignorados_sem_area,
                **(self.topologia.resumo() if self.topologia is not None else {})}


def janela_minima_recomendada(periodo_ms: float) -> float:
    """A janela precisa cobrir ao menos 1 período de telemetria; 2 períodos toleram 1 pacote perdido."""
    return 2 * periodo_ms


__all__ = ["MotorCEP", "Alarme", "Grupo", "janela_minima_recomendada"]
