# HDiSED · ETL sieci wodociągowej do grafu

Projekt 4 z przedmiotu HDiSED (Hurtownie Danych i Systemy Eksploracji Danych).
Sieć wodociągowa z EPANET (WNTR) → walidacja topologii i geometrii w PostGIS (dbt) → graf w Neo4j → zapytania Cypher, GDS i lokalny LLM.

- Architektura: [`docs/architektura.html`](docs/architektura.html)
- Kontekst i model danych: [`docs/context.md`](docs/context.md)
- Cele i plan sesji: [`docs/goals.md`](docs/goals.md) · postęp: [`docs/progress.md`](docs/progress.md) · decyzje: [`docs/decisions.md`](docs/decisions.md)

## Środowisko: Windows + WSL2

Projekt jest realizowany w WSL2. Repozytorium musi leżeć w systemie plików Linuksa (`~/projects/waternet-graph-etl`), nie w `/mnt/c/...`: dostęp z WSL do dysku Windows jest wielokrotnie wolniejszy, a bind mounty Dockera i podgląd zmian plików działają tam źle.

### Jednorazowa konfiguracja

1. **WSL2 + Ubuntu 24.04** (PowerShell jako administrator): `wsl --install -d Ubuntu-24.04`
2. **`.wslconfig`** w `C:\Users\<login>\.wslconfig` (potem `wsl --shutdown`):
   ```ini
   [wsl2]
   memory=8GB              # laptop z 8 GB RAM: 5GB
   networkingMode=mirrored # localhost wspólny dla Windows i WSL (Ollama, Neo4j Browser)
   ```
3. **Docker Desktop**: Settings → General → *Use the WSL 2 based engine*; Resources → WSL Integration → włącz dla Ubuntu-24.04.
4. **Narzędzia w Ubuntu**:
   ```bash
   sudo apt update && sudo apt install -y git make
   curl -LsSf https://astral.sh/uv/install.sh | sh   # uv: Python i zależności
   ```
5. **Claude Code w WSL**: instalacja według dokumentacji, uruchamiany z katalogu repozytorium.
6. **Ollama (tylko PC z RTX 2070)**: instalator Windows z ollama.com, potem w PowerShell `ollama pull qwen2.5-coder:7b`. Dzięki `networkingMode=mirrored` jest dostępna z WSL pod `http://localhost:11434`.
7. **QGIS** (opcjonalnie): wersja Windows; pliki z WSL są dostępne pod `\\wsl$\Ubuntu-24.04\home\<login>\projects\waternet-graph-etl`.

### Uruchomienie

```bash
mkdir -p ~/projects && cd ~/projects
git clone git@github.com:igorkotlarz1/waternet-graph-etl.git && cd waternet-graph-etl
cp .env.example .env            # zmień hasła
docker compose up -d            # PostGIS + Neo4j
uv sync                         # po Sesji 1
uv run hdised doctor
```

| Usługa | Adres | Login |
|---|---|---|
| PostGIS | `localhost:5432`, baza `hdised` | z `.env` |
| Neo4j Browser | http://localhost:7474 | `neo4j` / hasło z `.env` |

Laptop z 8 GB RAM: w `.env` ustaw `NEO4J_HEAP=512M`, `NEO4J_PAGECACHE=256M`. `docker compose down -v` czyści bazy.

## Praca z Claude Code

Praca idzie numerowanymi sesjami z `docs/goals.md`:

| Polecenie | Działanie |
|---|---|
| `/start-session 3` | wczytuje tylko kontekst sesji 3, tworzy gałąź `session/03-...`, przedstawia plan do akceptacji |
| `/end-session` | sprawdza testy i kryteria akceptacji, aktualizuje `progress.md` i `goals.md`, commituje |
| `/new-rule V07` | dodaje regułę walidacji według wspólnego wzorca (sesje 7–9) |

Między sesjami `/clear`, żeby każda zaczynała z czystym kontekstem. Stan między sesjami przechowują `docs/progress.md` i git.

## Struktura repozytorium

```
waternet-graph-etl/
├── CLAUDE.md                  # zasady dla Claude Code (ładowane automatycznie)
├── README.md
├── docker-compose.yml         # PostGIS 16 + 3.4, Neo4j 5.26 (APOC, GDS), opcjonalnie Ollama
├── .env.example
├── pyproject.toml             # Sesja 1 (uv, Typer, ruff, pytest)
├── Makefile                   # Sesja 1
├── .claude/skills/            # start-session, end-session, new-rule
├── docker/postgres-init/      # schematy raw, staging, validation, marts
├── docs/
│   ├── architektura.html      # dla prowadzącego
│   ├── context.md             # domena, architektura, model danych, reguły
│   ├── goals.md               # cele G1–G10 i plan sesji 1–16
│   ├── progress.md            # dziennik sesji
│   └── decisions.md           # ADR
├── etl/                       # pakiet Python + CLI hdised
│   ├── cli.py · config.py
│   ├── extract.py · georef.py · inject.py
│   ├── load_raw.py · load_graph.py
│   ├── report.py · evaluate.py
│   └── llm/                   # client.py · report.py · text2cypher.py
├── dbt/
│   ├── models/{staging,marts}/ (+ validation)
│   ├── tests/                 # reguły V06–V16
│   ├── macros/                # in_range, zbieranie wyników do issues
│   └── seeds/                 # validation_rules.csv
├── cypher/                    # q1..q8.cypher
├── tests/                     # pytest
├── data/{raw,injected,output}/
└── reports/
```
