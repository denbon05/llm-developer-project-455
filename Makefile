# The targets that share their name with a folder.
.PHONY: bench actions pdp guardrail

# Locally everything runs through uv. Hexlet's checker has no uv: it installs
# requirements.txt with pip and calls these targets with plain python.
UV := $(shell command -v uv 2>/dev/null)
RUN := $(if $(UV),uv run,)

help:
	@echo "make install    - зависимости (uv sync) и requirements.txt"
	@echo "make setup      - install + migrate + seed (так готовит базу автопроверка)"
	@echo "make infra      - postgres+pgvector (docker compose)"
	@echo "make migrate    - применить db/*.sql"
	@echo "make seed       - демо-данные + база знаний в Postgres"
	@echo "make up         - база, локальная модель и пять сервисов в tmux (сессия bank)"
	@echo "make down       - остановить их; база остаётся"
	@echo "make llm        - локальная модель на llama.cpp (:8081)"
	@echo "make bench      - скорость локальной модели (CLOUD=1 — облачной), LABEL=имя файла в runs/bench"
	@echo "make stand      - стенд готового: issuer + read-MCP + моки банка + веб-чат (:8100)"
	@echo "make api        - backend + оркестратор (BACKEND_PORT)         [агенты]"
	@echo "make actions    - action-MCP (:8220)                    [контракты]"
	@echo "make pdp        - PDP с политиками Dogwood (:9100)      [права]"
	@echo "make guardrail  - guardrail-сервис (:8300)              [guardrail]"
	@echo "make snapshot   - пересчитать векторы базы знаний (сервер эмбеддингов из EMBED_*)"
	@echo "make lint       - ruff по всему коду"
	@echo "make typecheck  - basedpyright по всему коду"
	@echo "make smoke      - проверки по шагам; G=N - одна группа:"
	@echo "                  0-5 контур, 6 провайдеры, 7 батарея, 8 guided decoding, 9 выпуск,"
	@echo "                  10 малые модели, 11 гибрид и деградация, 12 экономика, 13 датасет"
	@echo "make hooks      - подключить .githooks (pre-push гоняет гейт)"
	@echo "make eval       - прогон eval-батареи в runs/; LABEL=метка (без неё черновик)"
	@echo "make gate       - прогон батареи и сверка с thresholds.json"
	@echo "make gate-last  - сверка последнего прогона (runs/last), без нового прогона"
	@echo "make smoke-battery - короткая батарея для проверки выпуска"
	@echo "make scenarios  - диалоговые сценарии на живой LLM      [сценарии]"
	@echo "make dataset    - датасет дообучения: сбор + синтетика (стенд и api подняты)"
	@echo "make release    - выпуск: python -m scripts.release v0.X --notes ТЕКСТ"
	@echo "make verify     - та ли версия отвечает (check_version)"
	@echo "make rollback   - откат: python -m scripts.rollback v0.X"
	@echo "make metrics    - отчёт по llm_calls"
	@echo "make trace      - один ход: llm_calls, tool_calls, audit_log; T=trace_id, без него последний"
	@echo "make tco        - стоимость диалога и break-even"
	@echo "make reset      - вернуть демо-данные моков в исходное"

# requirements.txt follows uv.lock because Hexlet's checker installs from it.
# No hashes: the checker adds a ruff pin on pip's command line, and a hashed
# file makes pip demand a hash for that pin too. uv.lock keeps the hashes.
install:
ifdef UV
	uv sync
	uv export --quiet --frozen --no-default-groups --no-emit-project --no-hashes --format requirements-txt -o requirements.txt
else
	python -m pip install -r requirements.txt
endif

setup: install migrate seed

test: smoke

infra:
	docker compose -p bank-chat-ai up -d

migrate:
	$(RUN) python -m core.db migrate

seed:
	$(RUN) python -m core.seed

up: infra
	./scripts/up.sh

down:
	./scripts/down.sh

# A candidate model before its release, with the flags of scripts/launch_local.py,
# which serves released versions. Variables exported in the shell win over .env,
# as for the services: LLM_LOCAL_MODEL_PATH=... make llm serves another file.
llm:
	exported=$$(export -p); . ./.env; eval "$$exported"; exec llama-server -m "$$LLM_LOCAL_MODEL_PATH" --alias "$$LLM_LOCAL_MODEL" \
		-c $${LLM_LOCAL_CTX:-16384} -ngl 99 -fa on --parallel 1 --jinja \
		--host 127.0.0.1 --port 8081 --reasoning off

LABEL ?= run
CLIENTS ?= 1
TURNS ?= 4
bench:
	$(RUN) python -m bench.bench --label $(LABEL) --clients $(CLIENTS) --turns $(TURNS) $(if $(CLOUD),--cloud)

stand:
	$(RUN) python stand.py

# LOG_LEVEL is for our own lines (core/logging.py), --log-level for uvicorn's.
LOG_LEVEL ?= DEBUG
api:
	LOG_LEVEL=$(LOG_LEVEL) $(RUN) uvicorn app.main:app --host 127.0.0.1 --port $$($(RUN) python -c 'from core import config; print(config.BACKEND_PORT)') --log-level warning

actions:
	$(RUN) uvicorn actions.server:app --host 127.0.0.1 --port $$($(RUN) python -c 'from core import config; print(config.ACTIONS_PORT)') --log-level warning

pdp:
	$(RUN) python -m pdp.service

guardrail:
	$(RUN) python -m guardrail.service

snapshot:
	$(RUN) python -m kb.build_snapshot

lint:
	uv run ruff check .

typecheck:
	uv run basedpyright

# G picks one smoke group; without it every group runs.
G ?=
smoke:
	$(RUN) python tests/smoke.py $(G)

hooks:
	git config core.hooksPath .githooks

# LABEL=v0.2-base names the run: git ignores runs without a label (runs/*_run/),
# and a release needs a run it can commit.
eval:
	$(RUN) python -m evals.run_evals --label $(LABEL)

gate:
	$(RUN) python -m evals.run_evals --gate

# The gate on the last recorded run: no new run, so no models and no cost.
gate-last:
	$(RUN) python -m evals.gate

smoke-battery:
	$(RUN) python -m evals.smoke_battery

scenarios:
	$(RUN) python scripts/run_scenarios.py

dataset:
	$(RUN) python -m scripts.build_dataset --all

# POST-QA: drop make release and make rollback. Both scripts need a version
# and more, which a make target without variables can't pass; call the
# scripts instead.
release:
	$(RUN) python -m scripts.release

verify:
	$(RUN) python -m scripts.check_version

rollback:
	$(RUN) python -m scripts.rollback

metrics:
	$(RUN) python -m scripts.metrics_report

# T picks the turn; without it the newest one is shown.
T ?=
trace:
	$(RUN) python -m scripts.show_trace $(T)

tco:
	$(RUN) python -m scripts.tco

reset:
	curl -s -X POST http://127.0.0.1:8100/mock/admin/reset
