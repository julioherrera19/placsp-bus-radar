#!/usr/bin/env python3
"""Radar de licitaciones de transporte de viajeros (PLACSP) -> Telegram.

Fase 1: 100 % librería estándar, sin LLMs.
Descarga los feeds Atom/CODICE oficiales de sindicación de la PLACSP,
filtra por CPV de autobús/transporte de viajeros, ordena por importe
estimado descendente y envía un top a Telegram.

Feeds (ambos sin contratos menores):
  - sindicacion_643 : perfiles de contratante alojados en PLACSP
                      (estatal, autonómico y municipal con perfil propio).
  - sindicacion_1044: plataformas agregadas (CCAA/municipios que publican
                      en su plataforma y llegan a PLACSP por agregación).
Entre los dos se cubre ámbito municipal, regional y estatal. Se deduplica
por ID de entrada/expediente entre feeds y entre ejecuciones (state/seen.json).
"""
from __future__ import annotations

import argparse
import html
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

FEEDS = [
    ("perfiles", "https://contrataciondelsectorpublico.gob.es/sindicacion/"
                 "sindicacion_643/licitacionesPerfilesContratanteCompleto3.atom"),
    ("agregadas", "https://contrataciondelsectorpublico.gob.es/sindicacion/"
                  "sindicacion_1044/PlataformasAgregadasSinMenores.atom"),
]
# CPV transporte de viajeros por carretera / autobús.
# Pedidos: 60112000, 60130000, 60140000. Añadidos (alquiler de vehículos de
# pasajeros / autobuses con conductor, muy usados en contratos municipales
# y escolares): 60171000, 60172000. Configurable con CPV_PREFIXES.
DEFAULT_CPV_PREFIXES = ("60112000", "60130000", "60140000", "60171000", "60172000")
USER_AGENT = "placsp-bus-radar/0.1 (+https://github.com/julioherrera19/placsp-bus-radar)"


def local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def children(el, name):
    return [c for c in el if local(c.tag) == name]


def first(el, *names):
    """Primer descendiente (en orden de documento) cuyo localname esté en names."""
    for node in el.iter():
        if local(node.tag) in names and node is not el:
            return node
    return None


def text_of(el, *names) -> str:
    node = first(el, *names)
    return (node.text or "").strip() if node is not None and node.text else ""


def parse_amount(raw: str):
    try:
        return float(raw.replace(".", "").replace(",", ".")) if raw.count(",") == 1 and raw.rfind(",") > raw.rfind(".") else float(raw)
    except (ValueError, AttributeError):
        return None


@dataclass
class Licitacion:
    id: str
    expediente: str = ""
    titulo: str = ""
    organo: str = ""
    importe: float | None = None
    cpvs: list = field(default_factory=list)
    estado: str = ""
    lugar: str = ""
    plazo: str = ""
    enlace: str = ""
    actualizado: str = ""
    fuente: str = ""


def parse_entry(entry, fuente: str) -> Licitacion | None:
    lic_id = text_of(entry, "id")
    if not lic_id:
        return None
    enlace = ""
    for link in children(entry, "link"):
        href = link.get("href", "")
        if href:
            enlace = href
            break
    cpvs = sorted({(n.text or "").strip() for n in entry.iter()
                   if local(n.tag) == "ItemClassificationCode" and n.text})
    importe = None
    for tag in ("EstimatedOverallContractAmount", "TaxExclusiveAmount", "TotalAmount"):
        raw = text_of(entry, tag)
        if raw:
            importe = parse_amount(raw)
            if importe is not None:
                break
    # Órgano: primer Name dentro de ContractingParty > Party > PartyName
    organo = ""
    party = first(entry, "ContractingParty")
    if party is not None:
        organo = text_of(party, "Name")
    if not organo:  # plataformas agregadas: viene en el summary Atom
        import re
        m = re.search(r"Órgano de Contratación:\s*([^;]+)", text_of(entry, "summary"))
        organo = m.group(1).strip() if m else ""
    # Lugar de ejecución
    lugar = ""
    loc = first(entry, "RealizedLocation")
    if loc is not None:
        lugar = ", ".join(x for x in (text_of(loc, "CityName"),
                                      text_of(loc, "CountrySubentity")) if x)
    # Plazo de presentación
    plazo = ""
    deadline = first(entry, "TenderSubmissionDeadlinePeriod")
    if deadline is not None:
        plazo = " ".join(x for x in (text_of(deadline, "EndDate"),
                                     text_of(deadline, "EndTime")) if x)
    return Licitacion(
        id=lic_id,
        expediente=text_of(entry, "ContractFolderID"),
        titulo=text_of(entry, "title") or "(sin título)",
        organo=organo,
        importe=importe,
        cpvs=cpvs,
        estado=text_of(entry, "ContractFolderStatusCode"),
        lugar=lugar,
        plazo=plazo,
        enlace=enlace,
        actualizado=text_of(entry, "updated"),
        fuente=fuente,
    )


def fetch(url: str, timeout: int = 60) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT,
                                                "Accept": "application/atom+xml, application/xml"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        print(f"[feed] {resp.status} {url}", file=sys.stderr)
        return resp.read()


def parse_feed(data: bytes, fuente: str):
    """Devuelve (entradas, url_next, updated_del_feed). Tolera namespaces."""
    root = ET.fromstring(data)
    next_url, feed_updated = "", ""
    entries = []
    for child in root:
        name = local(child.tag)
        if name == "link" and child.get("rel") == "next":
            next_url = child.get("href", "")
        elif name == "updated":
            feed_updated = (child.text or "").strip()
        elif name == "entry":
            lic = parse_entry(child, fuente)
            if lic:
                entries.append(lic)
    return entries, next_url, feed_updated


def collect(feeds, cpv_prefixes, statuses, days_back, max_pages):
    """Descarga feeds paginando hacia atrás hasta cubrir days_back."""
    cutoff = datetime.now(timezone.utc) - timedelta(days=days_back)
    found: dict[str, Licitacion] = {}
    diagnostics = []
    # Los dos feeds en paralelo: el servidor PLACSP es lento (~13 MB/página).
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=len(feeds)) as pool:
        for partial, diags in pool.map(
                lambda f: _collect_feed(f, cpv_prefixes, statuses, cutoff, max_pages), feeds):
            diagnostics.extend(diags)
            for lic in partial:
                prev = found.get(lic.id)
                if prev is None or lic.actualizado > prev.actualizado:
                    found[lic.id] = lic
    return list(found.values()), diagnostics


def _collect_feed(feed, cpv_prefixes, statuses, cutoff, max_pages):
    fuente, start_url = feed
    found: dict[str, Licitacion] = {}
    diagnostics = []
    if True:
        url, pages = start_url, 0
        while url and pages < max_pages:
            pages += 1
            try:
                data = fetch(url)
            except urllib.error.HTTPError as e:
                diagnostics.append(f"{fuente}: HTTP {e.code} en {url}")
                print(f"[error] {diagnostics[-1]}", file=sys.stderr)
                break
            except Exception as e:  # red, TLS, timeout...
                diagnostics.append(f"{fuente}: {type(e).__name__} {e} en {url}")
                print(f"[error] {diagnostics[-1]}", file=sys.stderr)
                break
            try:
                entries, next_url, feed_updated = parse_feed(data, fuente)
            except ET.ParseError as e:
                diagnostics.append(f"{fuente}: XML no parseable en {url}: {e}")
                print(f"[error] {diagnostics[-1]}", file=sys.stderr)
                break
            oldest = None
            for lic in entries:
                try:
                    upd = datetime.fromisoformat(lic.actualizado)
                    oldest = upd if oldest is None or upd < oldest else oldest
                except ValueError:
                    pass
                if statuses and lic.estado not in statuses:
                    continue
                if not any(c.startswith(cpv_prefixes) for c in lic.cpvs):
                    continue
                # Dedupe entre feeds/páginas: gana la actualización más reciente.
                prev = found.get(lic.id)
                if prev is None or lic.actualizado > prev.actualizado:
                    found[lic.id] = lic
            print(f"[feed] {fuente} página {pages}: {len(entries)} entradas, "
                  f"acumuladas bus={len(found)}", file=sys.stderr)
            if oldest is not None and oldest.astimezone(timezone.utc) < cutoff:
                break
            url = urllib.parse.urljoin(url, next_url) if next_url else ""
    return list(found.values()), diagnostics


def fmt_eur(amount) -> str:
    if amount is None:
        return "importe no publicado"
    return f"{amount:,.0f} €".replace(",", ".")


def format_message(items, diagnostics, days_back) -> str:
    today = datetime.now().strftime("%d/%m/%Y")
    lines = [f"🚌 <b>Licitaciones bus PLACSP</b> · {today}",
             f"Top {len(items)} por importe (últimos {days_back} días, estado publicada)", ""]
    if not items:
        lines.append("Sin licitaciones nuevas de autobús en el periodo.")
    for i, lic in enumerate(items, 1):
        titulo = html.escape(lic.titulo[:220])
        if lic.enlace:
            titulo = f'<a href="{html.escape(lic.enlace, quote=True)}">{titulo}</a>'
        lines.append(f"<b>{i}. {fmt_eur(lic.importe)}</b> — {titulo}")
        meta = " · ".join(x for x in (lic.organo, lic.lugar) if x)
        if meta:
            lines.append(f"   {html.escape(meta)}")
        extra = []
        if lic.expediente:
            extra.append(f"Exp. {lic.expediente}")
        if lic.plazo:
            extra.append(f"plazo {lic.plazo}")
        if lic.cpvs:
            extra.append("CPV " + ",".join(lic.cpvs[:3]))
        if extra:
            lines.append("   " + html.escape(" · ".join(extra)))
        lines.append("")
    if diagnostics:
        lines.append("⚠️ Avisos: " + html.escape("; ".join(diagnostics)))
    return "\n".join(lines).strip()


def chunk(text: str, limit: int = 4000):
    """Trocea respetando líneas (límite Telegram: 4096)."""
    chunks, current = [], ""
    for line in text.split("\n"):
        while len(line) > limit:
            if current:
                chunks.append(current); current = ""
            chunks.append(line[:limit]); line = line[limit:]
        if len(current) + len(line) + 1 > limit:
            chunks.append(current); current = line
        else:
            current = f"{current}\n{line}" if current else line
    if current:
        chunks.append(current)
    return chunks


def send_telegram(token: str, chat_id: str, text: str) -> None:
    for part in chunk(text):
        payload = urllib.parse.urlencode({
            "chat_id": chat_id, "text": part, "parse_mode": "HTML",
            "disable_web_page_preview": "true",
        }).encode()
        req = urllib.request.Request(
            f"https://api.telegram.org/bot{token}/sendMessage", data=payload)
        with urllib.request.urlopen(req, timeout=30) as resp:
            body = json.loads(resp.read())
            if not body.get("ok"):
                raise RuntimeError(f"Telegram rechazó el mensaje: {body}")


def load_seen(path: Path) -> set:
    try:
        return set(json.loads(path.read_text(encoding="utf-8")).get("seen_ids", []))
    except (OSError, ValueError):
        return set()


def save_seen(path: Path, seen: set) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(
        {"seen_ids": sorted(seen), "updated": datetime.now(timezone.utc).isoformat()},
        ensure_ascii=False, indent=1), encoding="utf-8")


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--top-n", type=int, default=int(os.getenv("TOP_N", "10")))
    p.add_argument("--days-back", type=int, default=int(os.getenv("DAYS_BACK", "8")))
    p.add_argument("--max-pages", type=int, default=int(os.getenv("MAX_PAGES", "20")),
                   help="páginas Atom por feed (cada una ~400 entradas)")
    p.add_argument("--modo-prueba", action="store_true",
                   help="imprime el mensaje, no envía a Telegram ni guarda estado")
    p.add_argument("--forzar-envio", action="store_true",
                   help="ignora la deduplicación (muestra el top aunque ya se enviara)")
    p.add_argument("--state", default=os.getenv("STATE_FILE", "state/seen.json"))
    p.add_argument("--salida-json", default="",
                   help="ruta opcional para volcar el top en JSON (base Fase 2)")
    args = p.parse_args(argv)

    cpv_prefixes = tuple(x.strip() for x in
                         os.getenv("CPV_PREFIXES", ",".join(DEFAULT_CPV_PREFIXES)).split(",") if x.strip())
    statuses = {x.strip() for x in os.getenv("STATUSES", "PUB").split(",") if x.strip()}

    items, diagnostics = collect(FEEDS, cpv_prefixes, statuses,
                                 args.days_back, args.max_pages)
    # Fuera plazos ya vencidos (a veces siguen en estado PUB un día más).
    today = datetime.now().date().isoformat()
    items = [l for l in items if not l.plazo[:10] or l.plazo[:10] >= today]
    items.sort(key=lambda l: (l.importe is not None, l.importe or 0), reverse=True)
    print(f"[radar] {len(items)} licitaciones bus en periodo", file=sys.stderr)

    state_path = Path(args.state)
    seen = load_seen(state_path)
    fresh = items if args.forzar_envio else [l for l in items if l.id not in seen]
    top = fresh[:args.top_n]

    message = format_message(top, diagnostics, args.days_back)
    if args.salida_json:
        Path(args.salida_json).write_text(
            json.dumps([asdict(l) for l in top], ensure_ascii=False, indent=1),
            encoding="utf-8")

    if args.modo_prueba:
        print(message)
        return 0

    token, chat_id = os.getenv("TELEGRAM_BOT_TOKEN", ""), os.getenv("TELEGRAM_CHAT_ID", "")
    if not token or not chat_id:
        print("Faltan TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID (Secrets). "
              "Usa --modo-prueba para ver el mensaje sin enviar.", file=sys.stderr)
        return 2
    send_telegram(token, chat_id, message)
    save_seen(state_path, seen | {l.id for l in top})
    print(f"[radar] enviado top {len(top)}; estado guardado en {state_path}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
