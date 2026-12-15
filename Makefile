PYTHON ?= $(if $(filter Windows_NT,$(OS)),python,python3)
.PHONY: init-env models up core test verify stop status sandbox test-sandbox test-platform
init-env:
	$(PYTHON) infra/orchestrate.py init-env
models:
	$(PYTHON) infra/orchestrate.py models
up:
	$(PYTHON) infra/orchestrate.py up
core:
	$(PYTHON) infra/orchestrate.py core
sandbox:
	$(PYTHON) infra/orchestrate.py sandbox
test-sandbox:
	$(PYTHON) tests/platform/sandbox_smoke.py
test-platform:
	$(PYTHON) -m unittest discover -s tests/platform -p "test_*.py"
test:
	$(PYTHON) tests/acceptance_runner.py
verify:
	$(PYTHON) infra/orchestrate.py verify
stop:
	$(PYTHON) infra/orchestrate.py stop
status:
	$(PYTHON) infra/orchestrate.py status

.PHONY: platform-check platform-stop
platform-check:
	$(PYTHON) infra/orchestrate.py platform-check
platform-stop:
	$(PYTHON) infra/orchestrate.py platform-stop

.PHONY: test-embedding
test-embedding: models
	$(PYTHON) infra/orchestrate.py test-embedding

.PHONY: data-up data-check data-stop
data-up:
	$(PYTHON) infra/orchestrate.py data-up
data-check:
	$(PYTHON) infra/orchestrate.py data-check
data-stop:
	$(PYTHON) infra/orchestrate.py data-stop

.PHONY: data-verify
data-verify:
	$(PYTHON) infra/orchestrate.py data-verify

.PHONY: data-embed
data-embed:
	$(PYTHON) infra/orchestrate.py data-embed
