"""Mock do módulo 3 (supervisório): servidor na porta 5300 que recebe e mostra os 103/2.

Aplica a regra do contrato v1.1 para o módulo 3:
  * mesmo idAlarme = atualizar o alarme existente, UNINDO casasAfetadas e ficando com os demais
    campos do pacote de maior seq (também une os fragmentos UDP);
  * regra R2 encerra o alarme de idAlarmeOrigem.
Mostra no terminal e mantém um mapa HTML (Leaflet) atualizado.
"""
from __future__ import annotations

import argparse
import json
import signal
import sys
import threading
import time
from pathlib import Path

from str5 import config, log
from str5.contrato import pacotes as pk
from str5.contrato.codigos import TabelaCodigos
from str5.rede import criar_recepcao

CORES = {0: "#2e7d32", 1: "#c62828", 2: "#ef6c00", 3: "#6a1b9a", 4: "#1565c0"}


class Supervisorio:
    """Estado dos alarmes como o módulo 3 deve mantê-los (sem rede: testável)."""

    def __init__(self):
        self.alarmes: dict[str, dict] = {}
        self.trava = threading.Lock()
        self.latencias_ms: list[float] = []

    def aplicar(self, p: dict) -> tuple[str, dict]:
        with self.trava:
            self.latencias_ms.append(pk.agora_ms() - p["ts"])
            if p["regra"] == pk.REGRA_R2 and p.get("idAlarmeOrigem"):
                origem = self.alarmes.get(p["idAlarmeOrigem"])
                if origem:
                    origem["ativo"] = False
                    origem["encerradoPor"] = p["idAlarme"]
                    origem["duracaoMs"] = p.get("duracaoMs")
                a = {**p, "casas": set(p["casasAfetadas"]), "ativo": False, "reenvios": 0}
                self.alarmes[p["idAlarme"]] = a
                return "encerrado", a
            atual = self.alarmes.get(p["idAlarme"])
            if atual is None:
                a = {**p, "casas": set(p["casasAfetadas"]), "ativo": True, "reenvios": 0}
                self.alarmes[p["idAlarme"]] = a
                return "novo", a
            atual["casas"].update(p["casasAfetadas"])
            atual["reenvios"] += 1
            if p["seq"] >= atual["seq"]:
                for k, v in p.items():
                    if k != "casasAfetadas":
                        atual[k] = v
            return "atualizado", atual

    def ativos(self) -> list[dict]:
        with self.trava:
            return [a for a in self.alarmes.values() if a["ativo"]]


def _html(alarmes: list[dict], codigos: TabelaCodigos, emissores: int) -> str:
    dados = []
    for a in alarmes:
        dados.append({
            "id": a["idAlarme"], "regra": a["regra"], "codigo": a["codigoEvento"],
            "nome": codigos.nome(a["codigoEvento"]), "lat": a["latCentro"], "lon": a["lonCentro"],
            "raio": max(float(a["raioM"]), 25.0), "casas": len(a["casas"]), "ativo": a["ativo"],
            "area": a.get("quadra") or a.get("idTransformador") or a.get("idAlimentador") or a.get("idCausa") or "",
            "causa": a.get("nivelCausa", ""), "cor": CORES.get(a["codigoEvento"], "#455a64"),
            "origem": a.get("idAlarmeOrigem", ""), "duracao": a.get("duracaoMs"),
        })
    # Os campos vêm de pacotes da rede (sem autenticação): escapa para contexto <script> e,
    # no JS, todo texto passa por esc() antes de virar HTML.
    js = (json.dumps(dados, ensure_ascii=False)
          .replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026"))
    hora = time.strftime("%H:%M:%S")
    return f"""<!doctype html><html lang="pt-br"><head><meta charset="utf-8">
<meta http-equiv="refresh" content="2"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Mock Módulo 3 - Alarmes CEP</title>
<link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css"
 integrity="sha256-p4NxAoJBhIIN+hmNHrzRCf9tD/miZyoHS5obTRR9BMY=" crossorigin="">
<script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"
 integrity="sha256-20nQCchB9co0qIjJZRGuk2/Z9VM+kNiyxNV1lvTlZBo=" crossorigin=""></script>
<style>body{{margin:0;font:13px system-ui,sans-serif}}#mapa{{position:absolute;top:0;bottom:0;left:0;right:340px}}
#lado{{position:absolute;top:0;bottom:0;right:0;width:340px;overflow:auto;padding:8px;box-sizing:border-box;background:#fafafa}}
.a{{border-left:5px solid;padding:4px 6px;margin:4px 0;background:#fff}}.fim{{opacity:.55}}</style></head>
<body><div id="mapa"></div><div id="lado"><b>Mock módulo 3 · alarmes 103/2</b><br>
atualizado {hora} · emissores conectados: {emissores}<div id="lista"></div></div>
<script>
const A={js};
const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}})[c]);
const cor_ok=c=>/^#[0-9a-f]{{6}}$/i.test(c)?c:'#455a64';
const m=L.map('mapa');L.tileLayer('https://{{s}}.tile.openstreetmap.org/{{z}}/{{x}}/{{y}}.png',{{maxZoom:19,attribution:'© OpenStreetMap'}}).addTo(m);
const b=[];const lista=document.getElementById('lista');
A.slice().reverse().forEach(a=>{{
  const cor=a.ativo?cor_ok(a.cor):'#9e9e9e';
  if(a.regra!=='R2_RESTABELECIMENTO'){{
    L.circle([a.lat,a.lon],{{radius:a.raio,color:cor,fillOpacity:a.ativo?.35:.1,dashArray:a.regra.startsWith('R3')?'6':null}})
     .bindPopup(`<b>${{esc(a.id)}}</b> ${{esc(a.regra)}}<br>${{esc(a.nome)}} · ${{esc(a.casas)}} casas<br>${{esc(a.area)}} ${{esc(a.causa)}}`).addTo(m);
    b.push([a.lat,a.lon]);
  }}
  const d=document.createElement('div');d.className='a'+(a.ativo?'':' fim');d.style.borderColor=cor;
  d.innerHTML=`<b>${{esc(a.id)}}</b> ${{a.ativo?'ATIVO':'encerrado'}}<br>${{esc(a.regra)}} · ${{esc(a.nome)}}<br>${{esc(a.casas)}} casas · ${{esc(a.area)}} ${{esc(a.causa)}}`
   +(a.origem?`<br>encerra ${{esc(a.origem)}} (${{Math.round((a.duracao||0)/1000)}} s)`:'');
  lista.appendChild(d);
}});
if(b.length)m.fitBounds(b,{{maxZoom:16,padding:[30,30]}});else m.setView([-18.9186,-48.2772],12);
</script></body></html>"""


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="str5-mock3", description="Mock do módulo 3: recebe e mostra os 103/2")
    config.adicionar_argumentos(ap)
    ap.add_argument("--host", default="0.0.0.0")
    args = ap.parse_args(argv)
    cfg = config.de_argumentos(args)
    log.configurar(cfg)
    lg = log.obter("mock3")
    codigos = TabelaCodigos.de_config(cfg)
    sup = Supervisorio()
    arq_mapa = cfg.arquivo("mock3.mapa_html")
    arq_log = cfg.arquivo("mock3.log_alarmes")
    for a in (arq_mapa, arq_log):
        if a:
            a.parent.mkdir(parents=True, exist_ok=True)
    f_log = open(arq_log, "a", encoding="utf-8") if arq_log else None
    rx = None

    def ao_pacote(p: dict, t: float) -> None:
        if p["tipo"] != pk.ALARME_CEP:
            return
        if f_log:  # log local (não é pacote do contrato): guarda o instante de chegada p/ latência ponta a ponta
            f_log.write(json.dumps({**p, "_recebidoMs": pk.agora_ms()}, ensure_ascii=False) + "\n")
            f_log.flush()
        tipo, a = sup.aplicar(p)
        lat_ms = sup.latencias_ms[-1]
        nome = codigos.nome(p["codigoEvento"])
        area = p.get("quadra") or p.get("idTransformador") or p.get("idAlimentador") or p.get("idCausa") or "-"
        extra = f" causa={p.get('nivelCausa')}" if p.get("nivelCausa") else ""
        if tipo == "encerrado":
            print(f"[{time.strftime('%H:%M:%S')}] FIM     {p['idAlarme']} encerra {p.get('idAlarmeOrigem')} "
                  f"({len(p['casasAfetadas'])} casas, duração {p.get('duracaoMs', 0) / 1000:.1f} s)", flush=True)
        else:
            print(f"[{time.strftime('%H:%M:%S')}] {tipo.upper():<7} {p['idAlarme']} {p['regra']} {nome} "
                  f"área={area}{extra} casas={len(a['casas'])} eventos={p['quantidadeEventos']} "
                  f"raio={p['raioM']:.0f}m centro=({p['latCentro']:.5f},{p['lonCentro']:.5f}) "
                  f"latência≈{lat_ms:.0f}ms", flush=True)

    end = cfg.caminho("enderecos.supervisorio")
    rx = criar_recepcao(cfg, args.host, end["porta"], ao_pacote, "mock3.rede").iniciar()
    print(f"Mock do módulo 3 escutando em {args.host}:{rx.porta} ({cfg.caminho('transporte.tipo')}). "
          f"Mapa: {arq_mapa or 'desligado'}", flush=True)
    parar = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: parar.set())
    try:
        # reescreve o mapa 1x/s (também quando nada mudou, para o contador de emissores ficar em dia)
        while not parar.wait(1.0):
            if arq_mapa:
                with sup.trava:
                    lista = list(sup.alarmes.values())
                Path(arq_mapa).write_text(_html(lista, codigos, len(rx.conta.emissores_ativos)), encoding="utf-8")
    except KeyboardInterrupt:
        pass
    finally:
        rx.parar()
        if f_log:
            f_log.close()
        log.evento(lg, "mock3_encerrado", alarmes=len(sup.alarmes), **rx.conta.resumo())
    return 0


if __name__ == "__main__":
    sys.exit(main())
