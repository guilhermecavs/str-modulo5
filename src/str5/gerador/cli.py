"""CLI interativa do 5b: criar/apagar/listar eventos geográficos com o gerador rodando."""
from __future__ import annotations

import cmd
import shlex

from str5.cidade import NIVEIS, nivel_canonico
from str5.gerador import cenario as cen

AJUDA_CRIAR = """criar <codigo> <alvo...> [pct]
  alvos:
    quadra <id|#k>          ex.: criar 1 quadra Q-12        criar 1 quadra #5 60
    trafo  <id|#k>          ex.: criar 1 trafo T-00012
    alim   <id|#k>          ex.: criar 2 alim AL-003 30
    se     <id|#k>          ex.: criar 1 se SE-01
    circulo <lat> <lon> <raio_m>   ex.: criar 3 circulo -18.92 -48.26 250 50
    isoladas <n>            ex.: criar 1 isoladas 5   (casas espalhadas: NÃO deve gerar alarme)
    casas <id,id,...>       ex.: criar 1 casas 10,11,12
  pct (opcional): % das casas da área afetadas (padrão 100)
  #k = k-ésima área do nível em ordem alfabética"""


class CLI(cmd.Cmd):
    intro = ("Gerador 5b - eventos geográficos. Digite 'ajuda' para os comandos.\n"
             "Ex.: 'areas trafo' para ver ids; 'criar 1 trafo #3' para derrubar o 3º transformador.")
    prompt = "5b> "

    def __init__(self, app):
        super().__init__()
        self.app = app
        self.motor = app.motor

    # util
    def _erro(self, e: Exception) -> None:
        print(f"  erro: {e}")

    def emptyline(self) -> bool:
        return False

    def default(self, linha: str) -> None:
        print(f"  comando desconhecido: {linha.split()[0]!r}. Digite 'ajuda'.")

    def do_ajuda(self, _=""):
        """ajuda: lista os comandos"""
        print(AJUDA_CRIAR)
        print("""apagar <id|todos>     casas do evento voltam ao normal
listar                eventos ativos
areas <nivel> [n]     mostra ids de áreas (quadra|trafo|alim|se) com nº de casas
info <nivel> <id>     detalhes de uma área
codigos               tabela de codigoEvento
status                taxa de envio, conexão com o 5a, pendentes
cenario <arquivo>     roda um cenário YAML em segundo plano
rede [perda atraso jitter]  simula a rede de medição (ex.: rede 10 200 50 = 10% perda, 200±50 ms)
suspiro on|off        "último suspiro": a casa avisa na hora em que muda de estado
sair                  encerra o gerador""")

    def do_criar(self, arg: str):
        """criar <codigo> <alvo...> [pct]"""
        try:
            a = shlex.split(arg)
            if len(a) < 3:
                print(AJUDA_CRIAR)
                return
            codigo, tipo, resto = int(a[0]), a[1].lower(), a[2:]
            pct = 100.0
            if tipo == "circulo":
                alvo = {"circulo": [float(x) for x in resto[:3]]}
                pct = float(resto[3]) if len(resto) > 3 else pct
            elif tipo == "isoladas":
                alvo = {"isoladas": int(resto[0])}
            elif tipo == "casas":
                alvo = {"casas": [int(x) for x in resto[0].split(",")]}
                pct = float(resto[1]) if len(resto) > 1 else pct
            else:
                alvo = {nivel_canonico(tipo): resto[0]}
                pct = float(resto[1]) if len(resto) > 1 else pct
            casas, desc = cen.resolver_alvo(self.motor, alvo)
            if not casas:
                print("  nenhuma casa nessa área")
                return
            ev = self.motor.criar(codigo, casas, desc, pct)
            print(f"  criado {ev.id}: código {codigo} ({self.app.codigos.nome(codigo)}) em {desc}, "
                  f"{len(ev.casas)} casas")
        except (ValueError, KeyError, IndexError) as e:
            self._erro(e)

    def do_apagar(self, arg: str):
        """apagar <id|todos>"""
        arg = arg.strip()
        try:
            if arg in ("", "todos"):
                print(f"  {self.motor.apagar_todos()} eventos apagados")
            else:
                ev = self.motor.apagar(arg)
                print(f"  apagado {ev.id}: {len(ev.casas)} casas voltaram ao normal")
        except KeyError:
            print(f"  evento {arg!r} não existe (veja 'listar')")

    def do_listar(self, _=""):
        """listar: eventos ativos"""
        if not self.motor.eventos:
            print("  nenhum evento ativo")
        for ev in list(self.motor.eventos.values()):
            print(f"  {ev.id:<14} código {ev.codigo} {self.app.codigos.nome(ev.codigo):<14} "
                  f"{len(ev.casas):>6} casas  {ev.descricao}")

    def do_areas(self, arg: str):
        """areas <nivel> [n]"""
        try:
            a = arg.split()
            nivel = nivel_canonico(a[0] if a else "quadra")
            n = int(a[1]) if len(a) > 1 else 15
            areas = self.motor.cidade.areas(nivel)
            nomes = sorted(areas)
            print(f"  {len(nomes)} áreas de nível {nivel}; primeiras {min(n, len(nomes))}:")
            for k, nome in enumerate(nomes[:n], 1):
                print(f"   #{k:<4} {nome:<16} {len(areas[nome]):>6} casas")
        except (ValueError, IndexError) as e:
            self._erro(e)

    def do_info(self, arg: str):
        """info <nivel> <id>"""
        try:
            nivel, ident = arg.split()[:2]
            casas, desc = cen.resolver_alvo(self.motor, {nivel_canonico(nivel): ident})
            cs = [self.motor.cidade.casas[i] for i in casas]
            lat = sum(c.lat for c in cs) / len(cs)
            lon = sum(c.lon for c in cs) / len(cs)
            c0 = cs[0]
            print(f"  {desc}: {len(cs)} casas, centro ({lat:.5f}, {lon:.5f}); ex.: casa {c0.idCasa} "
                  f"quadra={c0.quadra} trafo={c0.idTransformador} alim={c0.idAlimentador} se={c0.idSubestacao}")
        except (ValueError, KeyError, IndexError) as e:
            self._erro(e)

    def do_codigos(self, _=""):
        """codigos: tabela de codigoEvento"""
        for n, c in sorted(self.app.codigos.codigos.items()):
            print(f"  {n}  {c.nome:<14} {c.descricao}")

    def do_status(self, _=""):
        """status"""
        for k, v in self.app.status().items():
            print(f"  {k}: {v}")

    def do_cenario(self, arg: str):
        """cenario <arquivo.yaml>"""
        try:
            self.app.rodar_cenario(arg.strip())
            print("  cenário iniciado em segundo plano (acompanhe com 'listar')")
        except (OSError, ValueError, KeyError) as e:
            self._erro(e)

    def do_rede(self, arg: str):
        """rede [perda_pct atraso_ms jitter_ms]"""
        try:
            a = [float(x) for x in arg.split()]
            if a:
                self.app.rede.configurar(*(a + [0, 0, 0])[:3])
            e = self.app.rede.estado()
            print(f"  rede de medição: perda {e['perdaPct']:g}%, atraso {e['atrasoMs']:g} ms ± {e['jitterMs']:g} ms; "
                  f"{e['descartados']} pacotes perdidos até agora")
        except (ValueError, TypeError) as e:
            self._erro(e)

    def do_suspiro(self, arg: str):
        """suspiro on|off"""
        if arg.strip() in ("on", "off"):
            self.motor.envio_imediato = arg.strip() == "on"
        print(f"  último suspiro: {'ligado' if self.motor.envio_imediato else 'desligado'}")

    def do_sair(self, _=""):
        """sair"""
        return True

    do_EOF = do_sair
    do_help = do_ajuda


__all__ = ["CLI", "NIVEIS"]
