#!/usr/bin/env python3
"""Общие пути прогона: каталог выдачи и рабочая папка разбора.

Структура задачи фиксирована, поэтому скрипты не угадывают её, а берут из окружения:

    SRC.COMPLEXITY/
      input/    исходные тексты и материалы фаззинга (скрипты только читают)
      output/   сдаточные отчёты        -> SRC_OUT
    <scratch>/  рабочие JSON разбора    -> SRC_WORK (вне каталога задачи)

SRC_OUT  — каталог выдачи; если не задан, берётся $SRC_ANALYSIS_BASE/output
           (SRC_ANALYSIS_BASE — сам каталог SRC.COMPLEXITY, старое имя переменной).
SRC_WORK — рабочая папка разбора; обязательна, чтобы в SRC.COMPLEXITY не появлялось
           третьей папки: промежуточные JSON живут в scratch.
"""
import os
import pathlib


def out_dir() -> pathlib.Path:
    """Каталог сдаточных отчётов (SRC.COMPLEXITY/output)."""
    v = os.environ.get('SRC_OUT', '').strip()
    if v:
        return pathlib.Path(v)
    base = os.environ.get('SRC_ANALYSIS_BASE', '').strip()
    if base:
        return pathlib.Path(base) / 'output'
    raise SystemExit('[x] не задан SRC_OUT — каталог выдачи <SRC.COMPLEXITY>/output')


def work_dir() -> pathlib.Path:
    """Рабочая папка разбора: JSON и промежуточные файлы, вне каталога задачи."""
    v = os.environ.get('SRC_WORK', '').strip()
    if not v:
        raise SystemExit('[x] не задан SRC_WORK — рабочая папка разбора вне SRC.COMPLEXITY '
                         '(например ~/.hermes/cache/scratch/<задача>)')
    return pathlib.Path(v)


def analysis_dir() -> pathlib.Path:
    """Каталог JSON разбора артефактов внутри рабочей папки."""
    d = work_dir() / 'analysis'
    d.mkdir(parents=True, exist_ok=True)
    return d
