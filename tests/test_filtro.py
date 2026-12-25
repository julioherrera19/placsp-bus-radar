#!/usr/bin/env python3
"""Tests del filtro anti-ruido. Ejecutar: python3 tests/test_filtro.py"""
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from filtrar_licitaciones import (DEFAULT_CPV_PREFIXES, classify_cpvs,
                                 format_message, parse_entry, relevance)

NS = 'xmlns="http://www.w3.org/2005/Atom" xmlns:cac="urn:cac" xmlns:cbc="urn:cbc"'


def entry(xml_body: str):
    return ET.fromstring(f"<entry {NS}>{xml_body}</entry>")


def base(title, project_inner, extra=""):
    return entry(f"""
      <id>urn:test:1</id><title>{title}</title>
      <updated>2026-12-25T10:00:00+01:00</updated>
      <cac:ContractFolderStatus><cbc:ContractFolderStatusCode>PUB</cbc:ContractFolderStatusCode></cac:ContractFolderStatus>
      <cac:ProcurementProject>{project_inner}</cac:ProcurementProject>{extra}""")


def req(code):
    return (f"<cac:RequiredCommodityClassification>"
            f"<cbc:ItemClassificationCode>{code}</cbc:ItemClassificationCode>"
            f"</cac:RequiredCommodityClassification>")


def add(code):
    return (f"<cac:AdditionalCommodityClassification>"
            f"<cbc:ItemClassificationCode>{code}</cbc:ItemClassificationCode>"
            f"</cac:AdditionalCommodityClassification>")


# 1. CPV principal de autobús -> alta, con valor estimado y base separados.
e = base("Servicio público de transporte urbano de Errenteria",
         req("60112000") +
         "<cac:BudgetAmount><cbc:TaxExclusiveAmount>1591622.47</cbc:TaxExclusiveAmount>"
         "<cbc:EstimatedOverallContractAmount>5729840.89</cbc:EstimatedOverallContractAmount>"
         "</cac:BudgetAmount>")
lic = parse_entry(e, "test")
assert lic.cpvs_principales == ["60112000"], lic
assert relevance(lic.cpvs_principales, lic.cpvs_lotes,
                 lic.cpvs_adicionales, DEFAULT_CPV_PREFIXES) == "alta"
assert lic.importe == 5729840.89 and lic.presupuesto_base == 1591622.47, lic
assert lic.categoria == "urbano"

# 2. Ruido tipo Melilla: bus solo como CPV adicional -> excluido.
e = base("Servicios generales centro de mayores",
         req("50700000") + add("60130000"))
p, l, a, _ = classify_cpvs(e)
assert relevance(p, l, a, DEFAULT_CPV_PREFIXES) == "ruido", (p, l, a)

# 3. Lote bus en contrato mixto -> revisar, fuera del top.
e = base("Servicios generales centro de mayores", req("50700000"),
         extra=f"<cac:ProcurementProjectLot><cac:ProcurementProject>"
               f"{req('60130000')}</cac:ProcurementProject></cac:ProcurementProjectLot>")
p, l, a, _ = classify_cpvs(e)
assert relevance(p, l, a, DEFAULT_CPV_PREFIXES) == "revisar", (p, l, a)

# 4. Principal y lote con el mismo CPV bus -> sigue siendo alta.
e = base("Transporte escolar", req("60130000"),
         extra=f"<cac:ProcurementProjectLot><cac:ProcurementProject>"
               f"{req('60130000')}</cac:ProcurementProject></cac:ProcurementProjectLot>")
p, l, a, _ = classify_cpvs(e)
assert relevance(p, l, a, DEFAULT_CPV_PREFIXES) == "alta", (p, l, a)

# 5. El mensaje muestra base sin IVA y sección revisar separada.
lic.relevancia = "alta"
msg = format_message([lic], [], 8, revisar=[lic])
assert "base sin IVA 1.591.622 €" in msg, msg
assert "Revisar: lote bus en contrato mixto" in msg, msg

print("OK: 5 tests del filtro anti-ruido")
