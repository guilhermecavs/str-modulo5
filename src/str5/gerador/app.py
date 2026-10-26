"""Executável do módulo 5b: `str5-gerador` (CLI interativa) ou `str5-gerador --cenario X --sem-cli`."""
from __future__ import annotations

import argparse
import signal
import sys
import threading
import time

from str5 import cidade as cid
from str5 import config, log, tempo_real
from str5.contrato import pacotes as pk
from str5.contrato.codigos import TabelaCodigos
from str5.gerador import cenario as cen
from str5.gerador.motor import MotorGerador
from str5.rede import criar_envio
from str5.rede.simulacao import RedeSimulada


class AppGerador:
    def __init__(self, cfg):
        self.cfg = cfg
        self.log = log.obter("gerador")
        self.codigos = TabelaCodigos.de_config(cfg)
        t = time.perf_counter()
        self.cidade = cid.carregar(cfg)
        log.evento(self.log, "base_carregada", **self.cidade.resumo(), ms=round((time.perf_counter() - t) * 1000))
        self.carimbador = pk.Carimbador(cfg.caminho("gerador.modulo"), cfg.caminho("contrato.idOrigem"),
                                        cfg.caminho("contrato.versao"))
        destino = cfg.caminho("enderecos.cep")
        self.saida = criar_envio(cfg, destino["host"], destino["porta"], self.carimbador, "gerador.saida")
        rs = cfg.caminho("gerador.rede_simulada")
        # o motor envia pela rede de medição simulada, que repassa (ou perde/atrasa) para a saída real
        self.rede = RedeSimulada(self.saida, self.carimbador, float(rs["perda_pct"]), float(rs["atraso_ms"]),
                                 float(rs["jitter_ms"]), int(rs["semente"]))
        self.motor = MotorGerador(cfg, self.cidade, self.rede, self.carimbador, self.codigos)
        self.roteiros: list[cen.Roteiro] = []
        self.terminou = threading.Event()
        self._t0 = time.monotonic()

    def iniciar(self) -> "AppGerador":
        self.saida.iniciar()
        self.motor.iniciar()
        return self

    def parar(self) -> None:
        for r in self.roteiros:
            r.parar()
        self.motor.parar()
        self.rede.parar()
        self.saida.parar(esvaziar_s=1.0)

    def rodar_cenario(self, caminho: str, encerrar_ao_fim: bool = False) -> cen.Roteiro:
        c = cen.carregar(caminho)
        r = cen.Roteiro(self.motor, c, float(self.cfg.caminho("tempo.fator_aceleracao")),
                        ao_fim=self.terminou.set if encerrar_ao_fim else None)
        self.roteiros.append(r.iniciar())
        return r

    def status(self) -> dict:
        s = self.saida.resumo()
        dt = max(1e-6, time.monotonic() - self._t0)
        return {"base": self.cidade.resumo(), **self.motor.resumo(), **s,
                "taxa_media_pps": round(s["enviados"] / dt, 1), "seq": self.carimbador.ultimo_seq,
                "rede_simulada": self.rede.estado(), "ultimo_suspiro": self.motor.envio_imediato,
                "tempo_real": tempo_real.registro().resumo(dt)}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="str5-gerador", description="Módulo 5b - gerador de eventos geográficos")
    config.adicionar_argumentos(ap)
    ap.add_argument("--cenario", help="roda este cenário YAML ao iniciar")
    ap.add_argument("--sem-cli", action="store_true", help="sem CLI interativa (docker/testes); "
                                                           "encerra ao fim do cenário")
    ap.add_argument("--exportar-base", metavar="CSV", help="só exporta a base de casas para CSV e sai")
    ap.add_argument("--web", action="store_true", help="liga a interface web com mapa (gerador.web.*)")
    ap.add_argument("--abrir", action="store_true", help="com --web: abre a página no navegador")
    args = ap.parse_args(argv)
    cfg = config.de_argumentos(args)
    log.configurar(cfg)
    tempo_real.configurar(cfg)
    if args.exportar_base:
        c = cid.carregar(cfg)
        c.exportar_csv(args.exportar_base)
        print(f"base exportada: {args.exportar_base} {c.resumo()}")
        return 0
    app = AppGerador(cfg).iniciar()
    signal.signal(signal.SIGTERM, lambda *_: app.terminou.set())
    web = None
    if args.web:
        from str5.gerador.web import InterfaceWeb
        w = cfg.caminho("gerador.web")
        web = InterfaceWeb(app, w["host"], int(w["porta"]), int(w["max_pontos"])).iniciar()
        print(f"Interface web do 5b: {web.url}", flush=True)
        if args.abrir:
            import webbrowser
            webbrowser.open(web.url)
    try:
        if args.cenario:
            app.rodar_cenario(args.cenario, encerrar_ao_fim=args.sem_cli)
        if args.sem_cli or (args.web and not sys.stdin.isatty()):
            app.terminou.wait()
        else:
            from str5.gerador.cli import CLI
            CLI(app).cmdloop()
    except KeyboardInterrupt:
        pass
    finally:
        if web:
            web.parar()
        app.parar()
        log.evento(app.log, "gerador_encerrado", **{k: v for k, v in app.status().items() if k != "base"})
    return 0


if __name__ == "__main__":
    sys.exit(main())
