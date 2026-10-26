"""Interface web do 5b: mapa da cidade para criar e apagar eventos com cliques.

Fica FORA do caminho de tempo real. O servidor HTTP roda nas suas próprias threads e só chama
os mesmos métodos que a CLI usa (MotorGerador.criar/apagar), que tomam a trava por microssegundos.
O escalonador da telemetria (thread própria, passo de 10 ms) não espera a página em momento algum.

Rotas (JSON):
  GET    /                      página (gerador/web/index.html)
  GET    /api/info              códigos, níveis, centro da cidade, cenários disponíveis
  GET    /api/areas?nivel=...   retângulo envolvente e nº de casas de cada área do nível
  GET    /api/quadra/<id>       transformadores, alimentadores e subestações dentro da quadra
  GET    /api/perto?lat=&lon=   quadra mais próxima do clique (até 300 m)
  GET    /api/estado            eventos ativos + status do envio (pkt/s, conexão com o 5a, seq)
  GET    /api/afetadas          casas afetadas [lat, lon, código] (amostradas até gerador.web.max_pontos)
  POST   /api/eventos           {"codigo": 1, "alvo": {"transformador": "T-00012"}, "pct": 100}
  DELETE /api/eventos/<id>      apaga um evento ("todos" apaga todos)
  POST   /api/cenario           {"arquivo": "config/cenarios/demo.yaml"}
  GET    /api/painel            métricas do 5a por segundo (busca em cep.painel; sem CORS no navegador)
  POST   /api/simulacao         {"perdaPct": 10, "atrasoMs": 200, "jitterMs": 50, "ultimoSuspiro": true}
"""
from __future__ import annotations

import json
import logging
import threading
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

import math

from str5.cidade import NIVEIS, distancia_m, nivel_canonico
from str5.config import RAIZ
from str5.contrato.codigos import NORMAL
from str5.gerador import cenario as cen
from str5.log import evento, obter

PAGINA = Path(__file__).with_name("web") / "index.html"
CORPO_MAX = 64 * 1024


class ErroRequisicao(Exception):
    def __init__(self, status: HTTPStatus, mensagem: str):
        super().__init__(mensagem)
        self.status = status
        self.mensagem = mensagem


class InterfaceWeb:
    def __init__(self, app, host: str, porta: int, max_pontos: int):
        self.app = app
        self.motor = app.motor
        self.cidade = app.cidade
        self.host, self.porta = host, porta
        self.max_pontos = max_pontos
        self.log = obter("gerador.web")
        self._areas: dict[str, list[dict]] = {}
        self._trava_areas = threading.Lock()
        self._ultimo = (time.monotonic(), 0)
        self.servidor: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    # ------------------------------------------------------------ ciclo de vida
    def iniciar(self) -> "InterfaceWeb":
        interface = self

        class Manipulador(_Manipulador):
            web = interface

        self.servidor = ThreadingHTTPServer((self.host, self.porta), Manipulador)
        self.servidor.daemon_threads = True
        self.porta = self.servidor.server_address[1]
        self._thread = threading.Thread(target=self.servidor.serve_forever, name="gerador.web", daemon=True)
        self._thread.start()
        evento(self.log, "interface_web", url=self.url)
        return self

    def parar(self) -> None:
        if self.servidor:
            self.servidor.shutdown()
            self.servidor.server_close()

    @property
    def url(self) -> str:
        host = "localhost" if self.host in ("127.0.0.1", "0.0.0.0", "") else self.host
        return f"http://{host}:{self.porta}/"

    # ------------------------------------------------------------ dados
    def info(self) -> dict:
        # enquadra onde estão 90% das casas: o município inclui zona rural esparsa e o mapa abriria longe demais
        lats = sorted(c.lat for c in self.cidade.casas)
        lons = sorted(c.lon for c in self.cidade.casas)
        k = len(lats) // 20
        pasta = RAIZ / "config" / "cenarios"
        return {
            "codigos": [{"numero": n, "nome": c.nome, "descricao": c.descricao}
                        for n, c in sorted(self.app.codigos.codigos.items()) if n != NORMAL],
            "niveis": list(NIVEIS),
            "limites": [lats[k], lons[k], lats[-1 - k], lons[-1 - k]],
            "base": self.cidade.resumo(),
            "cenarios": sorted(str(p.relative_to(RAIZ)) for p in pasta.glob("*.yaml")) if pasta.exists() else [],
        }

    def areas(self, nivel: str) -> list[dict]:
        nivel = nivel_canonico(nivel)
        with self._trava_areas:
            if nivel not in self._areas:
                lista = []
                for nome, idx in sorted(self.cidade.areas(nivel).items()):
                    la = [self.cidade.casas[i].lat for i in idx]
                    lo = [self.cidade.casas[i].lon for i in idx]
                    lista.append({"id": nome, "n": len(idx),
                                  "b": [round(min(la), 6), round(min(lo), 6), round(max(la), 6), round(max(lo), 6)]})
                self._areas[nivel] = lista
            return self._areas[nivel]

    def perto(self, lat: float, lon: float, raio_m: float = 300.0) -> dict:
        """Quadra cujo centro está mais perto do clique: robusto mesmo quando a "quadra" tem área ~0
        (na BDGD as casas de uma célula podem estar todas no mesmo poste)."""
        with self._trava_areas:
            if "_centros" not in self._areas:
                cen = []
                for nome, idx in self.cidade.areas("quadra").items():
                    cs = [self.cidade.casas[i] for i in idx]
                    cen.append((sum(c.lat for c in cs) / len(cs), sum(c.lon for c in cs) / len(cs), nome))
                self._areas["_centros"] = cen
            centros = self._areas["_centros"]
        kx = math.cos(math.radians(lat))
        melhor = min(centros, key=lambda c: (c[0] - lat) ** 2 + ((c[1] - lon) * kx) ** 2)
        d = distancia_m(lat, lon, melhor[0], melhor[1])
        if d > raio_m:
            raise ErroRequisicao(HTTPStatus.NOT_FOUND, "nenhuma casa por perto: clique numa área com casas")
        return {"id": melhor[2], "distanciaM": round(d, 1)}

    def quadra(self, ident: str) -> dict:
        idx = self.cidade.areas("quadra").get(ident)
        if idx is None:
            raise ErroRequisicao(HTTPStatus.NOT_FOUND, f"quadra {ident!r} não existe")
        casas = [self.cidade.casas[i] for i in idx]

        def contar(attr: str, nivel: str) -> list[dict]:
            ids = sorted({getattr(c, attr) for c in casas if getattr(c, attr)})
            areas = self.cidade.areas(nivel)
            return [{"id": x, "n": len(areas[x])} for x in ids]

        return {"id": ident, "n": len(casas), "transformadores": contar("idTransformador", "transformador"),
                "alimentadores": contar("idAlimentador", "alimentador"),
                "subestacoes": contar("idSubestacao", "subestacao")}

    def estado(self) -> dict:
        s = self.app.saida.resumo()
        agora = time.monotonic()
        t0, n0 = self._ultimo
        pps = (s["enviados"] - n0) / (agora - t0) if agora > t0 else 0.0
        self._ultimo = (agora, s["enviados"])
        eventos = [{"id": e.id, "codigo": e.codigo, "nome": self.app.codigos.nome(e.codigo), "casas": len(e.casas),
                    "descricao": e.descricao} for e in self.motor.eventos_snapshot()]
        return {"eventos": eventos, "casasAfetadas": self.motor.casas_afetadas(), "conectado5a": s["conectado"],
                "rede": self.app.rede.estado(), "ultimoSuspiro": self.motor.envio_imediato,
                "enviados": s["enviados"], "pendentes": s["pendentes"], "pps": round(pps, 1),
                "seq": self.app.carimbador.ultimo_seq, "atrasoMaxMs": self.motor.resumo()["atraso_max_ms"]}

    def afetadas(self) -> dict:
        lista = self.motor.afetadas_snapshot()
        passo = max(1, -(-len(lista) // self.max_pontos))  # teto: nunca passa de max_pontos
        casas = self.cidade.casas
        return {"total": len(lista), "amostrado": passo > 1,
                "pontos": [[casas[i].lat, casas[i].lon, cod] for i, cod in lista[::passo]]}

    def criar(self, corpo: dict) -> dict:
        try:
            codigo = int(corpo["codigo"])
            alvo = corpo["alvo"]
            pct = float(corpo.get("pct", 100))
        except (KeyError, TypeError, ValueError):
            raise ErroRequisicao(HTTPStatus.BAD_REQUEST, "esperado {codigo, alvo, pct}") from None
        if not isinstance(alvo, dict) or len(alvo) != 1:
            raise ErroRequisicao(HTTPStatus.BAD_REQUEST, "alvo deve ter exatamente uma chave")
        if codigo == NORMAL or not self.app.codigos.conhecido(codigo):
            raise ErroRequisicao(HTTPStatus.BAD_REQUEST, f"código {codigo} inválido")
        if not 0 < pct <= 100:
            raise ErroRequisicao(HTTPStatus.BAD_REQUEST, "pct deve estar entre 0 e 100")
        try:
            casas, desc = cen.resolver_alvo(self.motor, alvo)
        except (KeyError, ValueError, TypeError, IndexError) as e:
            raise ErroRequisicao(HTTPStatus.BAD_REQUEST, str(e).strip("'\"")) from None
        if not casas:
            raise ErroRequisicao(HTTPStatus.BAD_REQUEST, "nenhuma casa nessa área")
        ev = self.motor.criar(codigo, casas, desc, pct)
        return {"id": ev.id, "codigo": ev.codigo, "casas": len(ev.casas), "descricao": ev.descricao}

    def apagar(self, ident: str) -> dict:
        if ident == "todos":
            return {"apagados": self.motor.apagar_todos()}
        try:
            ev = self.motor.apagar(ident)
        except KeyError:
            raise ErroRequisicao(HTTPStatus.NOT_FOUND, f"evento {ident!r} não existe") from None
        return {"apagado": ev.id, "casas": len(ev.casas)}

    def painel(self) -> dict:
        import urllib.request
        cfg = self.app.cfg
        host = cfg.caminho("enderecos.cep.host")
        url = f"http://{'127.0.0.1' if host in ('0.0.0.0', '') else host}:{cfg.caminho('cep.painel.porta')}/metricas"
        try:
            with urllib.request.urlopen(url, timeout=0.5) as r:  # endereço vem da configuração, nunca do navegador
                return json.loads(r.read())
        except (OSError, ValueError):
            return {"serie": [], "erro": "painel do 5a indisponível"}

    def simulacao(self, corpo: dict) -> dict:
        r = self.app.rede
        try:
            perda = float(corpo.get("perdaPct", r.perda_pct))
            atraso = float(corpo.get("atrasoMs", r.atraso_ms))
            jitter = float(corpo.get("jitterMs", r.jitter_ms))
            r.configurar(perda, atraso, jitter)
        except (TypeError, ValueError) as e:
            raise ErroRequisicao(HTTPStatus.BAD_REQUEST, str(e)) from None
        if "ultimoSuspiro" in corpo:
            self.motor.envio_imediato = bool(corpo["ultimoSuspiro"])
        return {"rede": r.estado(), "ultimoSuspiro": self.motor.envio_imediato}

    def cenario(self, corpo: dict) -> dict:
        arquivo = str(corpo.get("arquivo", ""))
        permitidos = self.info()["cenarios"]
        if arquivo not in permitidos:  # só os cenários do repositório: nada de caminho arbitrário vindo da rede
            raise ErroRequisicao(HTTPStatus.BAD_REQUEST, f"cenário desconhecido; use um de {permitidos}")
        self.app.rodar_cenario(arquivo)
        return {"iniciado": arquivo}


class _Manipulador(BaseHTTPRequestHandler):
    web: InterfaceWeb
    server_version = "str5-gerador"

    def log_message(self, formato, *args):  # requisições vão para o log estruturado, em nível DEBUG
        evento(self.web.log, "http", logging.DEBUG, requisicao=formato % args)

    def _responder(self, status: HTTPStatus, dados, tipo: str = "application/json; charset=utf-8") -> None:
        corpo = dados if isinstance(dados, bytes) else json.dumps(dados, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", tipo)
        self.send_header("Content-Length", str(len(corpo)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(corpo)

    def _corpo(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        if n > CORPO_MAX:
            raise ErroRequisicao(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "corpo muito grande")
        try:
            d = json.loads(self.rfile.read(n) or b"{}")
        except (json.JSONDecodeError, UnicodeDecodeError):
            raise ErroRequisicao(HTTPStatus.BAD_REQUEST, "JSON inválido") from None
        if not isinstance(d, dict):
            raise ErroRequisicao(HTTPStatus.BAD_REQUEST, "esperado objeto JSON")
        return d

    def _tratar(self, metodo: str) -> None:
        url = urlparse(self.path)
        partes = [unquote(p) for p in url.path.strip("/").split("/") if p]
        w = self.web
        try:
            if metodo == "GET" and not partes:
                self._responder(HTTPStatus.OK, PAGINA.read_bytes(), "text/html; charset=utf-8")
            elif metodo == "GET" and partes == ["api", "info"]:
                self._responder(HTTPStatus.OK, w.info())
            elif metodo == "GET" and partes == ["api", "areas"]:
                nivel = parse_qs(url.query).get("nivel", ["quadra"])[0]
                try:
                    self._responder(HTTPStatus.OK, w.areas(nivel))
                except ValueError as e:
                    raise ErroRequisicao(HTTPStatus.BAD_REQUEST, str(e)) from None
            elif metodo == "GET" and partes == ["api", "perto"]:
                q = parse_qs(url.query)
                try:
                    lat, lon = float(q["lat"][0]), float(q["lon"][0])
                except (KeyError, ValueError):
                    raise ErroRequisicao(HTTPStatus.BAD_REQUEST, "use ?lat=..&lon=..") from None
                self._responder(HTTPStatus.OK, w.perto(lat, lon))
            elif metodo == "GET" and len(partes) == 3 and partes[:2] == ["api", "quadra"]:
                self._responder(HTTPStatus.OK, w.quadra(partes[2]))
            elif metodo == "GET" and partes == ["api", "estado"]:
                self._responder(HTTPStatus.OK, w.estado())
            elif metodo == "GET" and partes == ["api", "afetadas"]:
                self._responder(HTTPStatus.OK, w.afetadas())
            elif metodo == "POST" and partes == ["api", "eventos"]:
                self._responder(HTTPStatus.CREATED, w.criar(self._corpo()))
            elif metodo == "DELETE" and len(partes) == 3 and partes[:2] == ["api", "eventos"]:
                self._responder(HTTPStatus.OK, w.apagar(partes[2]))
            elif metodo == "GET" and partes == ["api", "painel"]:
                self._responder(HTTPStatus.OK, w.painel())
            elif metodo == "POST" and partes == ["api", "simulacao"]:
                self._responder(HTTPStatus.OK, w.simulacao(self._corpo()))
            elif metodo == "POST" and partes == ["api", "cenario"]:
                self._responder(HTTPStatus.OK, w.cenario(self._corpo()))
            else:
                raise ErroRequisicao(HTTPStatus.NOT_FOUND, "rota não encontrada")
        except ErroRequisicao as e:
            self._responder(e.status, {"erro": e.mensagem})
        except Exception as e:  # erro inesperado não derruba o gerador
            evento(w.log, "erro_interface_web", logging.ERROR, rota=url.path, erro=repr(e))
            self._responder(HTTPStatus.INTERNAL_SERVER_ERROR, {"erro": "erro interno"})

    def do_GET(self):
        self._tratar("GET")

    def do_POST(self):
        self._tratar("POST")

    def do_DELETE(self):
        self._tratar("DELETE")
