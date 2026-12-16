# Test fixtures

Real records cut from a full snapshot by `make_resolver_fixture.py`, with values unchanged.

| Path | Source | License |
|---|---|---|
| `resolver/chembl/` | ChEMBL 37, EMBL-EBI | CC BY-SA 3.0 |
| `resolver/unichem/` | UniChem, EMBL-EBI | see the UniChem license |
| `resolver/pubchem/` | PubChem, NCBI | public |
| `resolver/uniprot/` | UniProt, reviewed human entries | CC BY 4.0 |
| `resolver/wikidata/` | Wikidata | CC0 |
| `chembl_CHEMBL112.json` | ChEMBL REST API (mechanisms and targets of acetaminophen) | CC BY-SA 3.0 |

`chembl_CHEMBL112.json` holds the expected values for T3. It comes from the REST API, while the code under test
reads the bulk dump, so the two delivery paths check each other. Target records keep only the fields that are compared.
