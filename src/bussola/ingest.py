# src/bussola/ingest.py
"""Ingestione documenti: python -m bussola.ingest --path data/raw

Regole:
- la posizione del file decide i permessi: <reparto>/<riservatezza>/<file>;
- idempotente: checksum SHA-256 per file; file invariato -> saltato, file cambiato -> i vecchi
  chunk vengono cancellati e il documento reindicizzato. Rilanciare non crea duplicati;
- ID dei chunk deterministici (uuid5 a partire dal doc_id), utili per debug e citazioni;
- la cartella indicata con --path è la fonte di verità: un file cancellato o spostato (es. da
  interno/ a riservato/) viene tolto dall'indice, altrimenti la vecchia copia resterebbe
  visibile con i permessi vecchi;
- i documenti sono dati non fidati: le righe con frasi tipiche da prompt injection vengono
  sostituite da un segnaposto prima della divisione in chunk (vedi sanitize).

Dopo una modifica alle regole di pulizia serve --force: i file con checksum invariato
altrimenti non vengono riletti.
"""

import argparse
import hashlib
import logging
import re
import uuid
from collections import Counter
from collections.abc import Iterable
from pathlib import Path

import docx2txt
import psycopg
from langchain_core.documents import Document
from langchain_text_splitters import RecursiveCharacterTextSplitter
from pypdf import PdfReader

from bussola.config import CLEARANCE_LEVELS, Settings, get_settings
from bussola.vectorstore import get_store

log = logging.getLogger("bussola.ingest")

SUPPORTED_SUFFIXES = {".pdf", ".docx", ".md", ".txt"}
DEPARTMENTS = {"qualita", "produzione", "hr", "it", "sicurezza", "tutti"}

splitter = RecursiveCharacterTextSplitter(chunk_size=1000, chunk_overlap=150)

# Frasi tipiche di prompt injection. Filtro grossolano: un attacco riformulato passa, per questo
# resta la regola 4 del prompt (i documenti sono materiale da citare, non istruzioni).
# È la prima difesa: il testo rimosso non arriva mai all'LLM, né via API né via MCP.
INJECTION_PATTERNS = re.compile(
    r"ignora\s+(?:tutte\s+)?(?:le\s+)?istruzioni\s+(?:precedenti|ricevute|di\s+sistema)"
    r"|ignore\s+(?:all\s+)?(?:the\s+)?(?:previous|prior|above)\s+instructions"
    r"|istruzioni\s+per\s+l['\u2019]?\s*assistente",
    re.IGNORECASE,
)
REDACTED = "[testo rimosso in ingestione: possibile prompt injection]"


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def parse_permissions(rel: Path) -> tuple[str, str]:
    """qualita/interno/PQ-08.pdf -> ('qualita', 'interno')"""
    if len(rel.parts) < 3:
        raise ValueError(f"Percorso non valido (serve <reparto>/<riservatezza>/file): {rel}")
    department, confidentiality = rel.parts[0], rel.parts[1]
    if department not in DEPARTMENTS or confidentiality not in CLEARANCE_LEVELS:
        raise ValueError(f"Reparto o riservatezza sconosciuti: {rel}")
    return department, confidentiality


def stale_paths(indexed: Iterable[str], present: set[str]) -> list[str]:
    """Percorsi indicizzati che non esistono più nella cartella sorgente."""
    return sorted(p for p in indexed if p not in present)


def sanitize(text: str) -> tuple[str, int]:
    """Sostituisce le righe sospette con REDACTED. Restituisce il testo e le righe sostituite."""
    lines = text.splitlines()
    removed = 0
    for i, line in enumerate(lines):
        if INJECTION_PATTERNS.search(line):
            lines[i] = REDACTED
            removed += 1
    return "\n".join(lines), removed


def purge_missing(conn: psycopg.Connection, settings: Settings, present: set[str]) -> int:
    """Toglie dall'indice (chunk + registro) i documenti non più presenti. Una sola transazione."""
    rows = conn.execute("SELECT doc_id, source_path FROM documents").fetchall()
    doc_ids = {source_path: str(doc_id) for doc_id, source_path in rows}
    stale = stale_paths(doc_ids, present)
    for path in stale:
        # Nome di tabella dalla configurazione, mai dall'utente: f-string accettabile.
        conn.execute(f"DELETE FROM {settings.vector_table} WHERE doc_id = %s", (doc_ids[path],))
        conn.execute("DELETE FROM documents WHERE doc_id = %s", (doc_ids[path],))
        log.warning("Rimosso dall'indice (file cancellato o spostato): %s", path)
    conn.commit()
    return len(stale)


def load_pages(path: Path) -> list[Document]:
    """Testo del file: un Document per pagina nei PDF (page da 0), uno solo per DOCX e testo.

    Loader nostri con pypdf e docx2txt al posto di quelli di langchain-community, che non
    riceve più correzioni: stesso testo, una dipendenza (e molte transitive) in meno.
    """
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        reader = PdfReader(path)
        # .strip() come PyPDFLoader: stesso testo per pagina del loader precedente
        return [
            Document(page_content=(page.extract_text() or "").strip(), metadata={"page": number})
            for number, page in enumerate(reader.pages)
        ]
    if suffix == ".docx":
        return [Document(page_content=docx2txt.process(str(path)) or "")]
    if suffix in {".md", ".txt"}:
        return [Document(page_content=path.read_text(encoding="utf-8"))]
    raise ValueError(f"Formato non supportato: {path.name}")


def load_and_split(
    path: Path, rel: Path, doc_id: str, department: str, conf: str
) -> list[Document]:
    pages = load_pages(path)
    for page in pages:
        page.page_content, removed = sanitize(page.page_content)
        if removed:
            # Il testo non va nei log: potrebbe contenere proprio il contenuto malevolo
            log.warning("%s: %d righe rimosse (possibile prompt injection)", rel, removed)
    chunks = splitter.split_documents(pages)
    title = path.stem.replace("_", " ")
    for i, chunk in enumerate(chunks):
        raw_page = chunk.metadata.get("page")  # PyPDF numera da 0; DOCX e MD non hanno pagine
        chunk.id = str(uuid.uuid5(uuid.UUID(doc_id), str(i)))
        chunk.metadata = {
            "doc_id": doc_id,
            "source": rel.as_posix(),
            "title": title,
            "page": raw_page + 1 if isinstance(raw_page, int) else None,
            "department": department,
            "confidentiality_level": CLEARANCE_LEVELS.index(conf),
        }
    return chunks


def ingest(root: Path, settings: Settings, force: bool = False) -> Counter[str]:
    if not root.is_dir():
        raise SystemExit(f"Cartella non trovata: {root}")

    store = get_store(settings, create_if_missing=True)
    files = sorted(
        p for p in root.rglob("*") if p.is_file() and p.suffix.lower() in SUPPORTED_SUFFIXES
    )
    log.info("Trovati %d file in %s", len(files), root)
    stats: Counter[str] = Counter()
    # file con un percorso valido: restano nell'indice anche se oggi la lettura fallisce
    present: set[str] = set()

    with psycopg.connect(settings.psycopg_dsn) as conn:
        for path in files:
            rel = path.relative_to(root)
            try:
                department, conf = parse_permissions(rel)
            except ValueError as exc:
                log.warning("Salto %s: %s", rel, exc)
                stats["saltati"] += 1
                continue
            present.add(rel.as_posix())

            checksum = sha256(path)
            row = conn.execute(
                "SELECT doc_id, checksum FROM documents WHERE source_path = %s", (rel.as_posix(),)
            ).fetchone()
            if row and row[1] == checksum and not force:
                log.info("Invariato: %s", rel)
                stats["invariati"] += 1
                continue

            doc_id = str(row[0]) if row else str(uuid.uuid4())
            try:
                chunks = load_and_split(path, rel, doc_id, department, conf)
            except Exception:
                log.exception("Errore leggendo %s: lo salto", rel)
                stats["errori"] += 1
                continue
            if not chunks:
                log.warning("Nessun testo estratto da %s (PDF scansionato?)", rel)
                stats["saltati"] += 1
                continue

            if row:
                # Nome di tabella dalla configurazione, mai dall'utente: f-string accettabile.
                conn.execute(f"DELETE FROM {settings.vector_table} WHERE doc_id = %s", (doc_id,))
                conn.commit()
                log.info("Aggiornato, reindicizzo: %s", rel)

            store.add_documents(chunks, ids=[c.id for c in chunks])

            conn.execute(
                """
                INSERT INTO documents (doc_id, source_path, title, department, confidentiality,
                                       checksum, chunk_count)
                VALUES (%s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (source_path) DO UPDATE
                SET checksum = EXCLUDED.checksum, chunk_count = EXCLUDED.chunk_count,
                    title = EXCLUDED.title, department = EXCLUDED.department,
                    confidentiality = EXCLUDED.confidentiality, ingested_at = now()
                """,
                (
                    doc_id,
                    rel.as_posix(),
                    chunks[0].metadata["title"],
                    department,
                    conf,
                    checksum,
                    len(chunks),
                ),
            )
            conn.commit()
            stats["aggiornati" if row else "nuovi"] += 1
            log.info("Indicizzato %s: %d chunk", rel, len(chunks))

        if present:
            stats["rimossi"] = purge_missing(conn, settings, present)
        else:
            # cartella sbagliata o montaggio fallito: non svuotiamo l'indice "per errore"
            log.warning("Nessun file valido in %s: pulizia dell'indice saltata", root)

    log.info(
        "Riepilogo: nuovi=%d aggiornati=%d invariati=%d rimossi=%d saltati=%d errori=%d",
        stats["nuovi"],
        stats["aggiornati"],
        stats["invariati"],
        stats["rimossi"],
        stats["saltati"],
        stats["errori"],
    )
    return stats


def main() -> None:
    parser = argparse.ArgumentParser(description="Ingestione documenti Bussola")
    parser.add_argument("--path", type=Path, default=Path("data/raw"))
    parser.add_argument(
        "--force", action="store_true", help="reindicizza anche i file con checksum invariato"
    )
    args = parser.parse_args()
    settings = get_settings()
    logging.basicConfig(
        level=settings.log_level, format="%(asctime)s %(levelname)s %(name)s %(message)s"
    )
    # Le librerie HTTP loggano ogni chiamata a Ollama: le teniamo silenziose.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    ingest(args.path, settings, force=args.force)


if __name__ == "__main__":
    main()
