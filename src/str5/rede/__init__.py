"""Fábrica de transporte: escolhe TCP (padrão do contrato) ou UDP broadcast pela configuração."""
from __future__ import annotations

from str5.contrato.pacotes import Carimbador
from str5.rede.comum import AoEnviado, AoPacote, EnvioBase


def criar_recepcao(cfg, host: str, porta: int, ao_pacote: AoPacote, nome: str):
    if cfg.caminho("transporte.tipo") == "udp":
        from str5.rede.udp import ReceptorUDP
        return ReceptorUDP(cfg, host, porta, ao_pacote, nome)
    from str5.rede.tcp import ServidorTCP
    return ServidorTCP(cfg, host, porta, ao_pacote, nome)


def criar_envio(cfg, host: str, porta: int, carimbador: Carimbador, nome: str,
                ao_enviado: AoEnviado | None = None) -> EnvioBase:
    if cfg.caminho("transporte.tipo") == "udp":
        from str5.rede.udp import EmissorUDP
        destino = host if host not in ("", "broadcast") else cfg.caminho("transporte.udp.destino_broadcast")
        return EmissorUDP(cfg, destino, porta, carimbador, nome, ao_enviado)
    from str5.rede.tcp import ClienteTCP
    return ClienteTCP(cfg, host, porta, carimbador, nome, ao_enviado)
