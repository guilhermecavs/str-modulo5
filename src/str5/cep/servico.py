"""Executável do módulo 5a (CEP): `str5-cep`.

Arquitetura de execução (threads):
    [rede: 1 thread por emissor] --put_nowait--> [fila limitada] --> [thread do motor CEP] --> [cliente TCP p/ mód. 3]
                                                                        ^ tick a cada cep.tick_ms
    [thread de métricas] lê contadores a cada cep.metricas.intervalo_ms

A rede nunca bloqueia no processamento: se a fila encher, o pacote é descartado e contabilizado.
"""
from __future__ import annotations

import argparse
import collections
import json
import logging
import queue
import signal
import sys
import threading
import time

from str5 import cidade as cid
from str5 import config, log
from str5.cep.metricas import Latencias, RegistroCSV, rss_mb
from str5.cep.motor import MotorCEP
from str5.cep.topologia import TopologiaCEP
from str5.contrato import pacotes as pk
from str5.contrato.codigos import TabelaCodigos
from str5.rede import criar_envio, criar_recepcao
from str5.tempo_real import Definicao, registro
from str5 import tempo_real


def id_execucao() -> str:
    """Instante de início em base 36 (ex.: 't3k9qz'): idAlarme não se repete se o 5a reiniciar."""
    n, dig, s = int(time.time()), "0123456789abcdefghijklmnopqrstuvwxyz", ""
    while n:
        n, r = divmod(n, 36)
        s = dig[r] + s
    return s


class Populacao:
    """N_casas por área para o modo proporcional: base (arquivo/sintética) e/ou aprendida.

    aprendida: casas distintas vistas por área (precisa da extensão codigo_normal, em que toda casa
    manda telemetria). Memória limitada ao tamanho da cidade.
    """

    def __init__(self, modo: str, base: dict[str, int] | None):
        self.modo = modo
        self.base = base or {}
        self.vistas: dict[str, set[int]] = {}

    def observar(self, area: str, id_casa: int) -> None:
        if self.modo != "arquivo":
            self.vistas.setdefault(area, set()).add(id_casa)

    def __call__(self, area: str) -> int | None:
        b = self.base.get(area, 0) if self.modo != "aprendida" else 0
        v = len(self.vistas.get(area, ())) if self.modo != "arquivo" else 0
        return max(b, v) or None


class ServicoCEP:
    def __init__(self, cfg, host: str = "0.0.0.0"):
        self.cfg = cfg
        self.log = log.obter("cep")
        self.codigos = TabelaCodigos.de_config(cfg)
        c = cfg.caminho("cep")
        self.carimbador = pk.Carimbador(c["modulo"], cfg.caminho("contrato.idOrigem"), cfg.caminho("contrato.versao"))
        self.cidade = self._carregar_base()
        self.populacao = self._montar_populacao()
        prefixo = f"{c['modulo']}-{id_execucao()}"
        self.motor = MotorCEP(cfg, self._emitir, self.populacao, prefixo)
        self.motor.codigos_conhecidos = set(self.codigos.codigos)
        if c["r3"]["ativo"]:
            if self.cidade is not None and self.cidade.pai["transformador"]:
                self.motor.topologia = TopologiaCEP(cfg, self.cidade, self._emitir, prefixo, self.motor._ids)
            else:
                log.evento(self.log, "r3_desligado_sem_hierarquia", logging.WARNING)
        self.fila: queue.Queue = queue.Queue(maxsize=int(c["fila_max"]))
        self.fila_pico = 0
        self.descartados_fila = 0
        self.tick_s = c["tick_ms"] / 1000.0
        self.lat_total = Latencias(int(c["metricas"]["amostras_latencia"]))     # gatilho -> enviado ao socket
        self.lat_motor = Latencias(int(c["metricas"]["amostras_latencia"]))     # gatilho -> alarme gerado
        self._gatilhos: dict[int, float] = {}
        self._trava_gatilhos = threading.Lock()
        sup = cfg.caminho("enderecos.supervisorio")
        self.saida = criar_envio(cfg, sup["host"], sup["porta"], self.carimbador, "cep.saida",
                                 ao_enviado=self._ao_enviado)
        porta = cfg.caminho("enderecos.cep.porta")
        self.rede = criar_recepcao(cfg, host, porta, self._ao_pacote, "cep.rede")
        self.alarmes_emitidos = 0
        # painel ao vivo: pior latência e nº de 103/1 processados no segundo corrente
        self._seg_lat_alarme = 0.0
        self._seg_resp_proc = 0.0
        self._serie: collections.deque = collections.deque(maxlen=int(cfg.caminho("cep.painel.pontos")))
        self._painel = None
        self._t_alarme = registro().tarefa(Definicao(
            "cadeia_alarme", "esporadica", None, float(cfg.caminho("tempo_real.prazo_processar_ms")),
            "103/1 que completou a regra -> 103/2 entregue ao socket (RT-02); medição de cadeia"))
        self._parar = threading.Event()
        self._threads: list[threading.Thread] = []
        self.csv = RegistroCSV(cfg.arquivo("cep.metricas.arquivo_csv"))
        self._t0 = time.monotonic()

    def _carregar_base(self) -> cid.Cidade | None:
        """Base de casas (mesma do 5b): população por área (R1 proporcional) e árvore (R3)."""
        if self.cfg.caminho("cep.populacao") == "aprendida" and not self.cfg.caminho("cep.r3.ativo"):
            return None
        try:
            cidade = cid.carregar(self.cfg, para_cep=True)
            log.evento(self.log, "base_carregada", **cidade.resumo())
            return cidade
        except (OSError, ValueError) as e:
            if self.cfg.caminho("cep.populacao") == "arquivo":
                raise
            log.evento(self.log, "sem_base", logging.WARNING, erro=str(e))
            return None

    def _montar_populacao(self) -> Populacao:
        modo = self.cfg.caminho("cep.populacao")
        base = None
        if modo != "aprendida" and self.cidade is not None:
            base = self.cidade.contagem(self.cfg.caminho("cep.area"))
        elif modo != "aprendida":
            log.evento(self.log, "populacao_sem_base_usando_aprendida", logging.WARNING)
        return Populacao(modo, base)

    # ------------------------------------------------------------ threads de rede (produtores)
    def _ao_pacote(self, p: dict, t: float) -> None:
        if p["tipo"] != pk.EVENTO_GEO:
            return  # heartbeat (já contabilizado) ou tipo que não é para nós
        try:
            self.fila.put_nowait((p, t, pk.agora_ms()))
        except queue.Full:
            self.descartados_fila += 1
            if self.descartados_fila in (1, 100) or self.descartados_fila % 10000 == 0:
                log.evento(self.log, "fila_cheia_descartando", logging.ERROR, descartados=self.descartados_fila)

    # ------------------------------------------------------------ thread do motor (consumidor)
    def _laco_motor(self) -> None:
        tr = self.cfg.caminho("tempo_real")
        monitorar = bool(tr["monitorar"])
        t_proc = registro().tarefa(Definicao(
            "processar_103_1", "esporadica", 1000.0 / float(tr["taxa_projeto_pps"]), float(tr["prazo_processar_ms"]),
            "da chegada no socket ao fim do processamento no motor (inclui espera na fila)"))
        t_tick = registro().tarefa(Definicao(
            "tick_cep", "periodica", self.tick_s * 1000, self.tick_s * 1000,
            "expiração da janela, reenvios agregados e R3"))
        proximo_tick = time.monotonic() + self.tick_s
        while not self._parar.is_set():
            espera = max(0.0, proximo_tick - time.monotonic())
            try:
                p, t, agora = self.fila.get(timeout=espera)
                tam = self.fila.qsize()
                if tam > self.fila_pico:
                    self.fila_pico = tam
                inicio = time.perf_counter()
                area = p.get(self.motor.atributo_area)
                if area:
                    self.populacao.observar(area, p["idCasa"])
                self.motor.processar(p, agora, t)
                fim = time.perf_counter()
                if fim - t > self._seg_resp_proc:
                    self._seg_resp_proc = fim - t
                if monitorar:
                    t_proc.registrar(t, inicio, fim)
            except queue.Empty:
                pass
            if time.monotonic() >= proximo_tick:
                inicio = time.monotonic()
                self.motor.tick(pk.agora_ms())
                if monitorar:
                    t_tick.registrar(proximo_tick, inicio, time.monotonic())
                proximo_tick += self.tick_s                     # período fixo (não acumula deriva)
                if proximo_tick < time.monotonic():
                    proximo_tick = time.monotonic() + self.tick_s  # muito atrasado: recomeça a grade

    def _emitir(self, campos: dict, t_gatilho: float | None) -> None:
        p = self.carimbador.novo(pk.ALARME_CEP, **campos)
        if t_gatilho is not None:
            self.lat_motor.registrar((time.perf_counter() - t_gatilho) * 1000)
            with self._trava_gatilhos:
                self._gatilhos[id(p)] = t_gatilho
        self.alarmes_emitidos += 1
        nome = self.codigos.nome(campos["codigoEvento"])
        log.evento(self.log, "alarme_103_2", idAlarme=campos["idAlarme"], regra=campos["regra"], codigo=nome,
                   casas=len(campos["casasAfetadas"]), raioM=campos["raioM"],
                   origem=campos.get("idAlarmeOrigem"))
        self.saida.enviar(p)

    def _ao_enviado(self, p: dict, t: float) -> None:
        with self._trava_gatilhos:
            t0 = self._gatilhos.pop(id(p), None)
        if t0 is not None:
            self.lat_total.registrar((t - t0) * 1000)
            if t - t0 > self._seg_lat_alarme:
                self._seg_lat_alarme = t - t0
            if self.cfg.caminho("tempo_real.monitorar"):
                self._t_alarme.registrar(t0, t0, t)

    # ------------------------------------------------------------ métricas
    def metricas(self) -> dict:
        r = self.rede.conta.resumo()
        return {
            "uptime_s": round(time.monotonic() - self._t0, 1),
            "recebidos": r["recebidos"], "invalidos": r["invalidos"], "perdidos_seq": r["perdidos_seq"],
            "emissores_ativos": r["emissores_ativos"], "emissores_perdidos": r["emissores_perdidos"],
            "fila": self.fila.qsize(), "fila_pico": self.fila_pico, "descartados_fila": self.descartados_fila,
            "alarmes_emitidos": self.alarmes_emitidos, "lat_alarme_ms": self.lat_total.percentis(),
            "lat_motor_ms": self.lat_motor.percentis(), "rss_pico_mb": round(rss_mb(), 1),
            "motor": self.motor.resumo(), "saida": self.saida.resumo(),
            "tempo_real": registro().resumo(time.monotonic() - self._t0),
        }

    def _laco_metricas(self) -> None:
        intervalo = self.cfg.caminho("cep.metricas.intervalo_ms") / 1000.0
        ultimo_n, ultimo_t = 0, time.monotonic()
        while not self._parar.wait(intervalo):
            m = self.metricas()
            agora = time.monotonic()
            pps = (m["recebidos"] - ultimo_n) / (agora - ultimo_t)
            ultimo_n, ultimo_t = m["recebidos"], agora
            lat = m["lat_alarme_ms"]
            log.evento(self.log, "metricas", pps=round(pps, 1), fila=m["fila"], fila_pico=m["fila_pico"],
                       perdidos_seq=m["perdidos_seq"], descartados_fila=m["descartados_fila"],
                       alarmes=m["alarmes_emitidos"], lat_p99_ms=lat.get("p99"), lat_max_ms=lat.get("max"),
                       rss_pico_mb=m["rss_pico_mb"], casas_afetadas=m["motor"]["casas_afetadas_janela"],
                       alarmes_ativos=m["motor"]["alarmes_ativos"], saida_pendentes=m["saida"]["pendentes"],
                       saida_conectada=m["saida"]["conectado"])
            self.csv.escrever({"ts": pk.agora_ms(), "pps": round(pps, 1), "fila": m["fila"],
                               "fila_pico": m["fila_pico"], "perdidos_seq": m["perdidos_seq"],
                               "descartados_fila": m["descartados_fila"], "alarmes": m["alarmes_emitidos"],
                               "lat_p50_ms": lat.get("p50"), "lat_p99_ms": lat.get("p99"),
                               "lat_max_ms": lat.get("max"), "rss_pico_mb": m["rss_pico_mb"]})

    def _laco_serie(self) -> None:
        """1 ponto por segundo para o painel: pkt/s, fila, perdas, alarmes e piores latências do segundo."""
        ant = (time.monotonic(), 0, 0, 0)
        while not self._parar.wait(1.0):
            r = self.rede.conta.resumo()
            agora = time.monotonic()
            dt = agora - ant[0]
            lat_al, resp = self._seg_lat_alarme, self._seg_resp_proc
            self._seg_lat_alarme = self._seg_resp_proc = 0.0
            self._serie.append({
                "ts": pk.agora_ms(), "pps": round((r["recebidos"] - ant[1]) / dt, 1), "fila": self.fila.qsize(),
                "perdidosSeq": r["perdidos_seq"], "perdidosSeg": r["perdidos_seq"] - ant[2],
                "alarmesSeg": self.alarmes_emitidos - ant[3], "latAlarmeMaxMs": round(lat_al * 1000, 3),
                "respProcMaxMs": round(resp * 1000, 3), "alarmesAtivos": len(self.motor.alarmes_ativos()),
                "casasAfetadas": len(self.motor.afetadas), "emissores": r["emissores_ativos"],
                "saidaConectada": self.saida.conectado,
            })
            ant = (agora, r["recebidos"], r["perdidos_seq"], self.alarmes_emitidos)

    def painel(self) -> dict:
        return {"serie": list(self._serie), "prazoMs": float(self.cfg.caminho("tempo_real.prazo_processar_ms")),
                "latAlarme": self.lat_total.percentis(), "descartadosFila": self.descartados_fila}

    def _iniciar_painel(self) -> None:
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        svc = self

        class Painel(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                if self.path.split("?")[0] != "/metricas":
                    self.send_error(404)
                    return
                corpo = json.dumps(svc.painel()).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(corpo)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(corpo)

        c = self.cfg.caminho("cep.painel")
        try:
            self._painel = ThreadingHTTPServer((c["host"], int(c["porta"])), Painel)
        except OSError as e:  # porta ocupada não pode impedir o CEP de funcionar
            log.evento(self.log, "painel_indisponivel", logging.WARNING, erro=str(e))
            return
        self._painel.daemon_threads = True
        threading.Thread(target=self._painel.serve_forever, name="cep.painel", daemon=True).start()
        log.evento(self.log, "painel_metricas", url=f"http://{c['host']}:{self._painel.server_address[1]}/metricas")

    # ------------------------------------------------------------ ciclo de vida
    def iniciar(self) -> "ServicoCEP":
        self.saida.iniciar()
        self.rede.iniciar()
        self._iniciar_painel()
        for alvo, nome in ((self._laco_motor, "cep.motor"), (self._laco_metricas, "cep.metricas"),
                           (self._laco_serie, "cep.serie")):
            t = threading.Thread(target=alvo, name=nome, daemon=True)
            t.start()
            self._threads.append(t)
        c = self.cfg.caminho("cep")
        log.evento(self.log, "cep_iniciado", area=c["area"], modo=c["r1"]["modo"], n_min=c["r1"]["n_min"],
                   p_min=c["r1"]["p_min"], janela_ms=self.motor.janela_ms,
                   extensoes=self.cfg.caminho("contrato.extensoes_v11"), transporte=self.cfg.caminho("transporte.tipo"))
        return self

    def parar(self) -> None:
        if self._painel:
            self._painel.shutdown()
            self._painel.server_close()
        self.rede.parar()
        self._parar.set()
        for t in self._threads:
            t.join(timeout=2)
        self.saida.parar(esvaziar_s=1.0)
        self.csv.fechar()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="str5-cep", description="Módulo 5a - CEP de causas raízes")
    config.adicionar_argumentos(ap)
    ap.add_argument("--host", default="0.0.0.0", help="endereço de escuta (padrão: todas as interfaces)")
    ap.add_argument("--resumo-json", help="grava as métricas finais neste arquivo ao encerrar")
    args = ap.parse_args(argv)
    cfg = config.de_argumentos(args)
    log.configurar(cfg)
    tempo_real.configurar(cfg)
    svc = ServicoCEP(cfg, args.host).iniciar()
    parar = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: parar.set())
    try:
        parar.wait()
    except KeyboardInterrupt:
        pass
    finally:
        svc.parar()
        m = svc.metricas()
        log.evento(svc.log, "cep_encerrado", **m)
        if args.resumo_json:
            with open(args.resumo_json, "w", encoding="utf-8") as f:
                json.dump(m, f, ensure_ascii=False, indent=2)
    return 0


if __name__ == "__main__":
    sys.exit(main())

