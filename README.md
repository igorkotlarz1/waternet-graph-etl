# waternet-graph-etl

Course project for **HDiSED** (Data Warehouses and Data Mining Systems), Project 4: an ETL pipeline that turns a water distribution network into a graph.
EPANET network (WNTR) → topology and geometry validation in PostGIS (dbt) → graph in Neo4j → Cypher queries, GDS analytics and a local LLM.

- Architecture: [`docs/architecture.html`](docs/architecture.html)
- Context and data model: [`docs/context.md`](docs/context.md)
- Goals and session plan: [`docs/goals.md`](docs/goals.md) · progress: [`docs/progress.md`](docs/progress.md) · decisions: [`docs/decisions.md`](docs/decisions.md)

## Environment: Windows + WSL2

The project runs in WSL2. The repository must live on the Linux file system (`~/projects/waternet-graph-etl`), not under `/mnt/c/...`: access from WSL to the Windows drive is many times slower, and Docker bind mounts and file watching work poorly there.

### One-time setup

1. **WSL2 + Ubuntu** (PowerShell as administrator): `wsl --install -d Ubuntu`. Check with `wsl -l -v` that VERSION is 2.
2. **`.wslconfig`** in `C:\Users\<login>\.wslconfig` (then run `wsl --shutdown`):
   ```ini
   [wsl2]
   memory=8GB              # laptop with 8 GB RAM: 5GB
   networkingMode=mirrored # shared localhost between Windows and WSL (Ollama, Neo4j Browser)
   ```
3. **Docker Engine inside Ubuntu** (no Docker Desktop; quit or uninstall it so it does not take over the `docker` command):
   ```bash
   curl -fsSL https://get.docker.com | sudo sh        # ignore the "WSL DETECTED" warning, wait 20 s
   sudo usermod -aG docker $USER                       # docker without sudo
   grep -q systemd=true /etc/wsl.conf || printf '[boot]\nsystemd=true\n' | sudo tee -a /etc/wsl.conf
   sudo systemctl enable docker                        # start with WSL
   ```
   Then `wsl --shutdown` in PowerShell, reopen Ubuntu and check `docker run --rm hello-world` and `docker compose version`.
4. **Tools in Ubuntu**:
   ```bash
   sudo apt update && sudo apt install -y git make gh
   curl -LsSf https://astral.sh/uv/install.sh | sh   # uv: Python and dependencies
   gh auth login                                     # GitHub.com → HTTPS → browser
   ```
5. **Claude Code in WSL**: install per the official docs and run it from the repository root.
6. **Ollama (PC with RTX 2070 only)**: Windows installer from ollama.com, then in PowerShell `ollama pull qwen2.5-coder:7b`. With `networkingMode=mirrored` it is reachable from WSL at `http://localhost:11434`.
7. **QGIS** (optional): Windows build; WSL files are available at `\\wsl$\Ubuntu\home\<login>\projects\waternet-graph-etl`.

### Running

```bash
mkdir -p ~/projects && cd ~/projects
gh repo clone igorkotlarz1/waternet-graph-etl && cd waternet-graph-etl
cp .env.example .env            # change the passwords
docker compose up -d            # PostGIS + Neo4j
uv sync                         # Python dependencies
uv run hdised doctor
```

| Service | Address | Login |
|---|---|---|
| PostGIS | `localhost:5432`, database `hdised` | from `.env` |
| Neo4j Browser | http://localhost:7474 | `neo4j` / password from `.env` |

Laptop with 8 GB RAM: set `NEO4J_HEAP=512M` and `NEO4J_PAGECACHE=256M` in `.env`. `docker compose down -v` wipes the databases.

## Working with Claude Code

Work proceeds in numbered sessions defined in `docs/goals.md`:

| Command | What it does |
|---|---|
| `/start-session 3` | loads only the context for session 3, creates branch `session/03-...`, presents a plan for approval |
| `/end-session` | runs tests, checks acceptance criteria, updates `progress.md` and `goals.md`, commits |
| `/new-rule V07` | adds a validation rule following the shared pattern (sessions 7–9) |

Run `/clear` between sessions so each one starts with a clean context. State between sessions is kept in `docs/progress.md` and git.

## Repository layout

```
waternet-graph-etl/
├── CLAUDE.md                  # rules for Claude Code (loaded automatically)
├── README.md
├── docker-compose.yml         # PostGIS 16 + 3.4, Neo4j 5.26 (APOC, GDS), optional Ollama
├── .env.example
├── pyproject.toml             # Session 1 (uv, Typer, ruff, pytest)
├── Makefile                   # Session 1
├── .claude/skills/            # start-session, end-session, new-rule
├── docker/postgres-init/      # raw, staging, validation, marts schemas
├── docs/
│   ├── architecture.html      # for the course instructor
│   ├── context.md             # domain, architecture, data model, rules
│   ├── goals.md               # goals G1–G10 and sessions 1–16
│   ├── progress.md            # session log
│   └── decisions.md           # ADRs
├── etl/                       # Python package + hdised CLI
│   ├── cli.py · config.py
│   ├── extract.py · georef.py · inject.py
│   ├── load_raw.py · load_graph.py
│   ├── report.py · evaluate.py
│   └── llm/                   # client.py · report.py · text2cypher.py
├── dbt/
│   ├── models/{staging,marts}/ (+ validation)
│   ├── tests/                 # rules V06–V16
│   ├── macros/                # in_range, collecting results into issues
│   └── seeds/                 # validation_rules.csv
├── cypher/                    # q1..q8.cypher
├── tests/                     # pytest
├── data/{raw,injected,output}/
└── reports/
```
