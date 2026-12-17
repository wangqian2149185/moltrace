# Test fixtures

Real records cut from a full snapshot by `make_resolver_fixture.py`, with values unchanged.

| Path | Source | License |
|---|---|---|
| `resolver/chembl/` | ChEMBL 37, EMBL-EBI | CC BY-SA 3.0 |
| `resolver/unichem/` | UniChem, EMBL-EBI | see the UniChem license |
| `resolver/pubchem/` | PubChem, NCBI | public |
| `resolver/uniprot/` | UniProt, reviewed human entries | CC BY 4.0 |
| `resolver/wikidata/` | Wikidata | CC0 |
| `resolver/uberon/` | UBERON + CL (terms the samples need, plus their ancestors) | CC BY 3.0 |
| `resolver/pharmgkb/` | PharmGKB (ClinPGx) pathways | CC BY-SA 4.0, no sale |
| `resolver/reactome/` | Reactome human BioPAX fragment | CC0 |
| `resolver/aopwiki/` | AOP-Wiki, three AOPs (`make_aopwiki_fixture.py`) | per-AOP: BY-SA, Open for adoption, All rights reserved |
| `chembl_CHEMBL112.json` | ChEMBL REST API (mechanisms and targets of acetaminophen) | CC BY-SA 3.0 |

`resolver/aopwiki/` keeps one AOP whose licence reserves all rights, so the tests can check that it is refused
rather than imported. `make_aopwiki_fixture.py` also appends to `resolver/uberon/uberon.obo` the ontology terms its
samples need, because `organs.py` walks that file to find the organ shown on the anatomogram.

`chembl_CHEMBL112.json` holds the expected values for T3. It comes from the REST API, while the code under test
reads the bulk dump, so the two delivery paths check each other. Target records keep only the fields that are compared.
