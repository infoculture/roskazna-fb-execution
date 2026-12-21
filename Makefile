# Команды для работы с репозиторием. Нужен uv: https://docs.astral.sh/uv/

# Папка, которую JupyterLab открывает в файловом браузере (тетрадки — в docs/).
NOTEBOOK_DIR ?= docs
# Дополнительные аргументы JupyterLab, например: make lab LAB_ARGS="--port 8890 --no-browser"
LAB_ARGS ?=

.PHONY: lab

# JupyterLab с тетрадками docs/examples.ipynb и docs/examples-parquet.ipynb.
# uv сам ставит зависимости extra «notebook» (pyproject.toml) в .venv при первом запуске.
lab:
	uv run --extra notebook jupyter lab --notebook-dir=$(NOTEBOOK_DIR) $(LAB_ARGS)
