# IMDX Incident Response Agent - Makefile
# Usage:
#   make run SCENARIO=bad_deploy
#   make replay SCENARIO=bad_deploy RUN=latest
#   make eval
#   make test

.PHONY: run replay eval test clean install help

# Default scenario
SCENARIO ?= bad_deploy
RUN ?= latest

# Python settings
PYTHON := python3
VENV := .venv
PYTHON_VENV := $(VENV)/bin/python
PIP_VENV := $(VENV)/bin/pip

# Directories
REPLAY_DIR := replays
LOG_DIR := logs
REPORT_DIR := reports
AGENT_DIR := agent

# Install dependencies
install: $(VENV)/bin/activate
	$(PIP_VENV) install -r requirements.txt

$(VENV)/bin/activate:
	python3 -m venv $(VENV)
	$(PIP_VENV) install --upgrade pip

# Run incident investigation
run:
	@echo "Running scenario: $(SCENARIO)"
	@$(PYTHON_VENV) -m agent.cli run --scenario $(SCENARIO)

# Replay incident from recorded LLM responses
replay:
	@echo "Replaying scenario: $(SCENARIO)"
	@if [ "$(RUN)" = "latest" ]; then \
		REPLAY_FILE=$$(ls -t $(REPLAY_DIR)/$(SCENARIO)_*/llm_responses.jsonl 2>/dev/null | head -1); \
		if [ -z "$$REPLAY_FILE" ]; then \
			echo "No replay file found for $(SCENARIO)"; \
			exit 1; \
		fi; \
	else \
		REPLAY_FILE=$(REPLAY_DIR)/$(RUN)/llm_responses.jsonl; \
	fi; \
	$(PYTHON_VENV) -m agent.cli replay --scenario $(SCENARIO) --file "$$REPLAY_FILE"

# Evaluate all scenarios
eval:
	@echo "Running evaluation on all scenarios..."
	@$(PYTHON_VENV) -m agent.cli eval

# Run unit tests
test:
	@$(PYTHON_VENV) -m pytest tests/ -v

# Clean generated files
clean:
	rm -rf $(REPLAY_DIR) $(LOG_DIR) $(REPORT_DIR) $(VENV) __pycache__ agent/__pycache__ agent/core/__pycache__ agent/graph/__pycache__ agent/scenarios/__pycache__
	find . -name "*.pyc" -delete
	find . -name "*.pyo" -delete
	find . -name ".pytest_cache" -delete

# Help
help:
	@echo "IMDX Incident Response Agent"
	@echo ""
	@echo "Usage:"
	@echo "  make run SCENARIO=bad_deploy          Run incident investigation"
	@echo "  make replay SCENARIO=bad_deploy       Replay from recorded LLM responses"
	@echo "  make replay SCENARIO=bad_deploy RUN=replays/bad_deploy_xxx/llm_responses.jsonl"
	@echo "  make eval                             Run evaluation on all scenarios"
	@echo "  make test                             Run unit tests"
	@echo "  make install                          Install dependencies"
	@echo "  make clean                            Clean generated files"
	@echo ""
	@echo "Practice scenarios: bad_deploy, memory_leak, cascade_timeout, noisy_neighbour, cert_expiry, transient_blip"
	@echo "Extended scenarios: ambiguous_root_cause, disk_full_storage, dns_failure"

# Docker
docker-build:
	docker build -t imdx-agent .

docker-run:
	docker run --rm -v $(PWD)/replays:/app/replays -v $(PWD)/logs:/app/logs -v $(PWD)/reports:/app/reports imdx-agent python3 -m agent.cli run --scenario $(SCENARIO)

docker-eval:
	docker run --rm -v $(PWD)/replays:/app/replays -v $(PWD)/logs:/app/logs -v $(PWD)/reports:/app/reports imdx-agent python3 -m agent.cli eval