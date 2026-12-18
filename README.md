# MolTrace

**English** | [简体中文](README.zh-CN.md)

A map of a molecule's pathways in the human body, **showing curated evidence only**.

Enter a molecule (name, CAS number, SMILES or database ID) and MolTrace shows its metabolic,
pharmacodynamic and toxicological pathways in the human body, located by organ and subcellular
compartment. Every interaction carries its source database and literature references.

## Core principle

**No predictions, ever.** When nothing is found, MolTrace says "no data". It never fills a gap with
a model, homology inference or similarity extrapolation. Every interaction shown has at least one
verifiable piece of evidence (PMID, DOI, patent number or regulatory document).

The full set of constraints is in [CLAUDE.md](CLAUDE.md) (in Chinese).

## Status

Early development (milestone M3). The web page reads real snapshot data: ChEMBL
mechanisms of action for 2,880 molecules with UniProt protein details, 3,058 curated metabolic and
transport steps from PharmGKB and Reactome, and 93 human adverse outcome pathways from AOP-Wiki
(389 events, 468 relations). Relations the sources state directly are tier A; 130 more are derived by
walking at most two curated reactions, shown dashed with their full path. A molecule with no record in
an integrated source is shown as "no record", with the reason.

## Documentation

The documents below are in Chinese.

| File | Contents |
|---|---|
| `CLAUDE.md` | Hard rules, license allowlist, identifier standards and evidence tiers |
| `DATA_SOURCES.md` | Data sources, license terms, access methods and known pitfalls |
| `ARCHITECTURE.md` | Architecture, the three rendering layers, milestones and open questions |
| `M1_TASKS.md` | Step-by-step M1 tasks with acceptance criteria |
| `M2_TASKS.md` | Step-by-step M2 tasks: pathway integration |
| `M3_TASKS.md` | Step-by-step M3 tasks: toxicology and cascades |
| `DECISIONS.md` | Decision log. Changes to sources, identifiers or evidence tiers must be recorded here |
| `docs/COVERAGE.md` | Coverage report for the current snapshot |
| `db/schema.sql` | Schema of the normalized graph |
| `prototype/` | M0 prototype for one molecule (acetaminophen), used to validate the visual design |

## Quick start

```bash
# Environment (Python 3.11+, Postgres)
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt

# Create the database
createdb moltrace && psql moltrace -v ON_ERROR_STOP=1 -f db/schema.sql

# Check the empty pipeline (downloads nothing)
.venv/bin/python etl/run_snapshot.py --dry-run

# Local preview: http://localhost:8000/web/index.html
# Needs a snapshot that has been loaded into Postgres, with its slices in data/slices/
./dev.sh
```

Development follows `M1_TASKS.md` in order. Each task must pass its acceptance criteria before the
next one starts.

To build a standalone copy with a handful of molecules baked in (no database, no local server):

```bash
.venv/bin/python tools/build_static.py --snapshot-id <snapshot> --out /tmp/moltrace-static
```

## Data sources and attribution

Anatomical images © EMBL-EBI Expression Atlas anatomogram (CC BY 4.0)
· Chinese names from Wikidata (CC0) · Mechanism data from ChEMBL (CC BY-SA 3.0) · Protein data from UniProt (CC BY 4.0).
See `DATA_SOURCES.md` for the full list.

## Disclaimer

This tool only displays records already curated in public databases. It makes no predictions or
inferences. Its content is not medical advice and must not be used for clinical decisions.
