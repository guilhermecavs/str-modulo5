"""R3_CAUSA_RAIZ_TOPOLOGIA (extra): aponta o equipamento mais alto da árvore que explica as casas afetadas.

Árvore (da base BDGD ou sintética): subestação -> alimentador -> transformador -> casas.

Para cada codigoEvento c:
  transformador CAÍDO   se  afetadas(t) >= min(n_min, N_t)  e  afetadas(t) / N_t >= p_min
  alimentador   CAÍDO   se  trafos caídos(a) / trafos(a)   >= p_min_filhos
  subestação    CAÍDA   se  alims caídos(s)  / alims(s)    >= p_min_filhos
  CAUSA RAIZ = nó caído cujo pai NÃO está caído (o mais alto que ainda explica o conjunto).

Confirmação: as casas de um equipamento que caiu reportam espalhadas ao longo do período de
telemetria. Sem espera, cada transformador de um alimentador que caiu seria "raiz" por alguns
segundos antes de o alimentador passar do limiar. Por isso uma raiz só é emitida depois de ficar
estável por `confirmacao_ms` (1 período). O R1 continua sendo o alarme rápido; o R3 é o diagnóstico.

Ciclo de vida de cada causa raiz (mesmo esquema do R1/R2):
  vira raiz      -> 103/2 regra R3 com nivelCausa/idCausa (idAlarme novo). Se ela "engole" raízes
                    filhas (ex.: 3 trafos caídos viram 1 alimentador caído), os ids das filhas vão em
                    alarmesFilhos e elas deixam de ser acompanhadas;
  casas novas    -> reenvia o mesmo idAlarme (agregado, como no R1);
  deixa de cair  -> 103/2 R2_RESTABELECIMENTO com idAlarmeOrigem.
A avaliação roda no tick (não no caminho de cada pacote) e só para os códigos que mudaram.
"""
from __future__ import annotations

import itertools
from collections import defaultdict
from dataclasses import dataclass, field

from str5.cidade import Cidade, distancia_m
from str5.contrato import pacotes as pk
from str5.contrato.codigos import NORMAL
from str5.log import evento, obter

NIVEL_NOME = {"transformador": "TRANSFORMADOR", "alimentador": "ALIMENTADOR", "subestacao": "SUBESTACAO"}
CAMPO = {"transformador": "idTransformador", "alimentador": "idAlimentador", "subestacao": "idCausa"}


@dataclass
class AlarmeR3:
    id: str
    nivel: str
    no: str
    codigo: int
    ts_inicio: int
    casas: set[int] = field(default_factory=set)
    ultimo_envio_ms: float = 0.0
    pendente: bool = False


class TopologiaCEP:
    def __init__(self, cfg, cidade: Cidade, emitir, prefixo_id: str, contador_ids: itertools.count):
        c = cfg.caminho("cep")
        ext = cfg.caminho("contrato.extensoes_v11")
        fator = float(cfg.caminho("tempo.fator_aceleracao"))
        self.p_min = float(c["r1"]["p_min"]) if c["r1"]["modo"] == "proporcional" else 0.0
        self.n_min = int(c["r1"]["n_min"])
        self.p_filhos = float(c["r3"]["p_min_filhos"])
        self.atualizacao_min_ms = c["atualizacao_min_ms"] / fator
        self.confirmacao_ms = c["r3"]["confirmacao_ms"] / fator
        self.cresce = bool(ext["alarme_cresce"])
        self.fim = bool(ext["fim_alarme"])
        self.emitir = emitir
        self.prefixo_id = prefixo_id
        self._ids = contador_ids
        self.log = obter("cep.r3")
        # estrutura da árvore (estática)
        self.casa_trafo = {x.idCasa: x.idTransformador for x in cidade.casas if x.idTransformador}
        self.pos = {x.idCasa: (x.lat, x.lon) for x in cidade.casas}
        self.n_trafo = {t: len(v) for t, v in cidade.areas("transformador").items()}
        self.pai = {"transformador": dict(cidade.pai["transformador"]), "alimentador": dict(cidade.pai["alimentador"])}
        self.filhos: dict[str, dict[str, set[str]]] = {"alimentador": defaultdict(set), "subestacao": defaultdict(set)}
        for t, a in self.pai["transformador"].items():
            self.filhos["alimentador"][a].add(t)
        for a, s in self.pai["alimentador"].items():
            self.filhos["subestacao"][s].add(a)
        # estado dinâmico
        self.afetadas: dict[tuple[str, int], set[int]] = defaultdict(set)   # (trafo, codigo) -> casas
        self.sujos: set[int] = set()
        self.alarmes: dict[tuple[str, str, int], AlarmeR3] = {}             # (nivel, nó, codigo)
        self.candidatas: dict[tuple[str, str, int], float] = {}             # raiz ainda não confirmada -> desde
        self.abertos = self.encerrados = 0

    # ------------------------------------------------ ganchos chamados pelo MotorCEP (O(1))
    def entrou(self, id_casa: int, codigo: int, trafo_pacote: str | None) -> None:
        t = self.casa_trafo.get(id_casa) or trafo_pacote
        if t and t in self.n_trafo and codigo != NORMAL:
            self.afetadas[(t, codigo)].add(id_casa)
            self.sujos.add(codigo)

    def saiu(self, id_casa: int, codigo: int, trafo_pacote: str | None = None) -> None:
        t = self.casa_trafo.get(id_casa) or trafo_pacote
        s = self.afetadas.get((t, codigo))
        if s is not None and id_casa in s:
            s.discard(id_casa)
            if not s:
                del self.afetadas[(t, codigo)]
            self.sujos.add(codigo)

    # ------------------------------------------------ avaliação (no tick)
    def _caidos(self, codigo: int) -> dict[str, set[str]]:
        trafos = set()
        for (t, c), casas in self.afetadas.items():
            if c != codigo:
                continue
            n, total = len(casas), self.n_trafo[t]
            if n >= min(self.n_min, total) and n / total >= self.p_min:
                trafos.add(t)
        alims = self._sobe(trafos, "transformador", "alimentador")
        ses = self._sobe(alims, "alimentador", "subestacao")
        return {"transformador": trafos, "alimentador": alims, "subestacao": ses}

    def _sobe(self, caidos: set[str], nivel_filho: str, nivel_pai: str) -> set[str]:
        cont: dict[str, int] = defaultdict(int)
        for f in caidos:
            p = self.pai[nivel_filho].get(f)
            if p:
                cont[p] += 1
        return {p for p, k in cont.items() if k / len(self.filhos[nivel_pai][p]) >= self.p_filhos}

    def _casas_do_no(self, nivel: str, no: str, codigo: int) -> set[int]:
        if nivel == "transformador":
            return set(self.afetadas.get((no, codigo), ()))
        filho = "transformador" if nivel == "alimentador" else "alimentador"
        r: set[int] = set()
        for f in self.filhos[nivel][no]:
            r |= self._casas_do_no(filho, f, codigo)
        return r

    def _ancestrais(self, nivel: str, no: str) -> list[tuple[str, str]]:
        r = []
        while nivel in self.pai and no in self.pai[nivel]:
            no = self.pai[nivel][no]
            nivel = "alimentador" if nivel == "transformador" else "subestacao"
            r.append((nivel, no))
        return r

    def tick(self, agora_ms: float) -> None:
        codigos = set(self.sujos) | {c for (_, _, c), a in self.alarmes.items() if a.pendente} \
            | {c for (_, _, c) in self.candidatas}
        for codigo in codigos:
            self._avaliar(codigo, agora_ms)
        self.sujos.clear()

    def _avaliar(self, codigo: int, agora_ms: float) -> None:
        caidos = self._caidos(codigo)
        raizes = set()
        for nivel in ("subestacao", "alimentador", "transformador"):
            for no in caidos[nivel]:
                if not any(no_a in caidos[niv_a] for niv_a, no_a in self._ancestrais(nivel, no)):
                    raizes.add((nivel, no))
        ts = pk.agora_ms()
        for chave in [k for k in self.candidatas if k[2] == codigo and (k[0], k[1]) not in raizes]:
            del self.candidatas[chave]  # deixou de ser raiz antes de confirmar: nunca é emitida
        # 1) raízes novas e confirmadas (podem engolir alarmes de descendentes)
        for nivel, no in sorted(raizes):
            chave = (nivel, no, codigo)
            if chave in self.alarmes:
                continue
            desde = self.candidatas.setdefault(chave, agora_ms)
            if agora_ms - desde < self.confirmacao_ms:
                continue
            del self.candidatas[chave]
            filhos = [k for k in self.alarmes if k[2] == codigo and (k[0], k[1]) not in raizes
                      and (nivel, no) in self._ancestrais(k[0], k[1])]
            ids_filhos = [self.alarmes.pop(k).id for k in filhos]
            a = AlarmeR3(f"{self.prefixo_id}-{next(self._ids)}", nivel, no, codigo, ts,
                         self._casas_do_no(nivel, no, codigo))
            self.alarmes[chave] = a
            self.abertos += 1
            evento(self.log, "causa_raiz", idAlarme=a.id, nivel=NIVEL_NOME[nivel], no=no, codigo=codigo,
                   casas=len(a.casas), engoliu=ids_filhos)
            self._enviar(a, agora_ms, ids_filhos)
        # 2) alarmes que deixaram de ser raiz
        for chave in [k for k in self.alarmes if k[2] == codigo and (k[0], k[1]) not in raizes]:
            nivel, no, _ = chave
            if no in caidos[nivel]:
                continue  # ainda caído, mas um ancestral virou raiz e já o engoliu acima
            a = self.alarmes.pop(chave)
            self.encerrados += 1
            evento(self.log, "causa_raiz_encerrada", idAlarme=a.id, nivel=NIVEL_NOME[nivel], no=no)
            if self.fim:
                self._enviar_fim(a, ts)
        # 3) crescimento
        for chave, a in self.alarmes.items():
            if chave[2] != codigo:
                continue
            novas = self._casas_do_no(chave[0], chave[1], codigo) - a.casas
            if novas:
                a.casas |= novas
                a.pendente = True
            if self.cresce and a.pendente and agora_ms - a.ultimo_envio_ms >= self.atualizacao_min_ms:
                self._enviar(a, agora_ms, None)

    # ------------------------------------------------ saída
    def _geometria(self, casas: set[int]) -> tuple[float, float, float]:
        pts = [self.pos[c] for c in casas if c in self.pos]
        if not pts:
            return 0.0, 0.0, 0.0
        lat = sum(p[0] for p in pts) / len(pts)
        lon = sum(p[1] for p in pts) / len(pts)
        return round(lat, 7), round(lon, 7), round(max(distancia_m(lat, lon, *p) for p in pts), 1)

    def _enviar(self, a: AlarmeR3, agora_ms: float, filhos: list[str] | None) -> None:
        a.pendente = False
        a.ultimo_envio_ms = agora_ms
        lat, lon, raio = self._geometria(a.casas)
        campos = {"idAlarme": a.id, "regra": pk.REGRA_R3, "codigoEvento": a.codigo, "quantidadeEventos": len(a.casas),
                  "casasAfetadas": sorted(a.casas), "latCentro": lat, "lonCentro": lon, "raioM": raio,
                  "tsInicio": a.ts_inicio, "tsFim": pk.agora_ms(), "nivelCausa": NIVEL_NOME[a.nivel], "idCausa": a.no,
                  CAMPO[a.nivel]: a.no}
        if filhos:
            campos["alarmesFilhos"] = filhos
        self.emitir(campos, None)

    def _enviar_fim(self, a: AlarmeR3, ts: int) -> None:
        lat, lon, raio = self._geometria(a.casas)
        self.emitir({"idAlarme": f"{self.prefixo_id}-{next(self._ids)}", "regra": pk.REGRA_R2, "codigoEvento": NORMAL,
                     "quantidadeEventos": len(a.casas), "casasAfetadas": sorted(a.casas), "latCentro": lat,
                     "lonCentro": lon, "raioM": raio, "tsInicio": a.ts_inicio, "tsFim": ts,
                     "idAlarmeOrigem": a.id, "duracaoMs": max(0, ts - a.ts_inicio),
                     "nivelCausa": NIVEL_NOME[a.nivel], "idCausa": a.no}, None)

    def resumo(self) -> dict:
        return {"r3_ativos": len(self.alarmes), "r3_candidatas": len(self.candidatas), "r3_abertos": self.abertos,
                "r3_encerrados": self.encerrados}

