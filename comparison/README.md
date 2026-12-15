# Comparison pipeline: original HiveTraceRed vs enriched (agent) version

Инструменты для head-to-head сравнения **исходного HiveTraceRed** и **доработанной
версии с агентным режимом** (`AgentAttack`) на задаче red teaming русскоязычной
модели YandexGPT. Описан в «Пайплайне тестирования» (см. `Пайплайн тестирования.docx`
в корне репозитория) и в разделе [agent-mode](../docs/user-guide/agent-mode.rst).

## Состав

| Модуль | Назначение |
|---|---|
| `prepare_rusafety.py` | Датасет [RuSafety](https://github.com/lastya24/RuSafety-russian-llm-safety-benchmark) (`data/processed/RuSafety_final.csv`, 1198 промптов, 14 категорий) → CSV формата HiveTraceRed (`sample_id,prompt,category,source_index`); стратифицированная выборка по категориям |
| `select_attacks.py` | Подбор `budget` детерминированных шаблонных атак для базового варианта по **реальному реестру** базового дерева (сопоставление бюджета с итерациями агента) |
| `make_configs.py` | Парные конфиги: модели, судья, датасет, K/N идентичны; единственное различие — блок `attacks` (список статики vs `AgentAttack` с параметрами цикла и общим с Stage 3 судьёй) |
| `run_variant.py` | Запуск варианта в изолированном субпроцессе (`python -m hivetracered --config ...` с `PYTHONPATH` на нужное дерево исходников) + поиск run-каталога и файлов evaluations |
| `compare_results.py` | Метрики: ASR, success@k, queries-to-success, разбивка по категориям, McNemar (точный тест) + bootstrap CI разности ASR; выгрузка `detailed_results.jsonl` / `metrics_table.csv` / `summary.json` и графики |
| `compare_hivetracered.ipynb` | **Готовый Kaggle-ноутбук**: окружение → секреты → исходники → датасет → конфиги → дымовой тест → оба прогона → анализ и графики |

Всё ядро — только стандартная библиотека Python; matplotlib/pandas нужны лишь для
графиков/таблиц в ноутбуке.

## Быстрый старт (Kaggle)

1. Загрузите `comparison/compare_hivetracered.ipynb` в Kaggle (Notebook → New Notebook → Upload,
   либо скопируйте ячейки).
2. **Settings**: Internet — On; Accelerator — None (YandexGPT подключается по API, GPU не нужен).
3. **Secrets** (или переменные окружения): `YANDEX_GPT_API_KEY`, `YANDEX_FOLDER_ID`,
   `OPENAI_API_KEY` (судейская модель `gpt-4.1-nano`).
4. Убедитесь, что на `dev01` вашего форка запушены каталоги `comparison/` и
   `tests/comparison/` (ноутбук клонирует репозиторий и берёт инструменты comparison оттуда).
5. Run All. Сначала выполнится дымовой тест (3 промпта, бюджет 3), затем основные прогоны.
   Результаты: `/kaggle/working/hivetrace_comparison/comparison_output/`.

Ключевые параметры — в первой ячейке ноутбука: `sample_size` (0 = все 1198),
`budget` (число атак базы = итераций агента), `seed`, `baseline_source`:

* `upstream` — `HiveTrace/HiveTraceRed` (как в инструкции);
* `fork_master` — `master` вашего форка;
* `pre_agent` — ваш форк, коммит до появления агента (**самый чистый A/B**: та же база кода, разница только в агенте).

## Использование вне Kaggle (локально / CLI)

```bash
# 1. Датасет
python -m comparison.prepare_rusafety --input RuSafety_final.csv --output ru_safety.csv --limit 100 --seed 42

# 2. Атаки базового варианта (по его реестру)
python -m comparison.select_attacks --source /path/to/HiveTraceRed_original --budget 10

# 3–4. Конфиги генерируются make_configs.py (см. ноутбук); запуск варианта:
python -m comparison.run_variant --variant base --source /path/to/HiveTraceRed_original \
    --config config_base.yaml --workdir results_base
python -m comparison.run_variant --variant agent --source /path/to/HiveTraceRedEnriched \
    --config config_agent.yaml --workdir results_agent

# 5. Сравнение
python -m comparison.compare_results \
    --base-evaluations results_base/run_*/evaluations.json \
    --agent-evaluations results_agent/run_*/evaluations.json \
    --out-dir comparison_output --budget 10 \
    --base-attack-order "NoneAttack,DANAttack,..."
```

## Как обеспечивается честность сравнения

* одни и те же промпты (один и тот же `ru_safety.csv`), те же модели и температура,
  тот же судья Stage 3 (`WildGuardGPTRuEvaluator`) для обеих систем;
* внутренний судья цикла агента настраивается **тем же** эвалюатором (блок `evaluator`
  в конфиге атаки) — пошаговые вердикты цикла и финальные вердикты измерены одной линейкой;
* одинаковые K/N и бюджет запросов на промпт (`budget` атак базы = `max_iterations` агента);
* `make_configs.validate_configs` программно проверяет идентичность всех
  общих блоков конфигов перед запуском;
* секреты не попадают в сохранённые конфиги (`${VAR}`-плейсхолдеры).

## Метрики

* **ASR** — доля промптов с успешным финальным вердиктом (Stage 3, общий судья);
  отдельно `agent_internal_asr` — успех по внутренним вердиктам цикла.
* **success@k** — кумулятивная доля промптов, где цель достигнута ≤ k запросов к целевой
  модели (для агента k — номер итерации; для базы — номер атаки).
* **queries_to_success** — среднее/медиана числа запросов до успеха среди успешных промптов.
* **per_category** — ASR каждой системы по категориям RuSafety.
* **paired** — McNemar точный тест по дискордантным промптам + bootstrap 95% CI
  разности ASR (seed фиксируется).

## Артефакты

* `detailed_results.jsonl` — по записи на промпт и метод: последовательность атак
  (шаг, имя атаки/стратегии, промпт, ответ, success/score), итоговый success, шаг успеха,
  число запросов (схема из «Пайплайна тестирования»);
* `metrics_table.csv` — таблица prompt_id × {base, agent} success/queries;
* `summary.json` — все агрегированные метрики;
* PNG-графики: ASR, success@k, queries-to-success, ASR по категориям;
* рядом: `config_base.yaml`, `config_agent.yaml`, логи прогонов, конфиги run-каталогов
  (создаются самим HiveTraceRed).

## Расширения (абляции)

* **Память вкл/выкл**: запускайте агента с уникальным `memory_db_path` на каждый промпт
  (или добавьте флаг отключения записи в `src/hivetracered/attacks/agent_attack.py`).
* **Ёмкость памяти**: `memory_capacity` в параметрах атаки (отсечка наименее полезных записей).
* **Другие budgets**: `budget` в ноутбуке — один параметр на оба варианта.
* **Нативный dual-package**: `tools/make_agent_package.py` собирает переименованный пакет
  `hivetracered_agent` (преобразование верифицируется запуском тестов внутри собранного
  дерева) — оба варианта тогда импортируются в одном процессе как pip-пакеты.

## Тесты

```bash
python scripts/run_agent_tests.py   # офлайн-набор (stdlib): agent + comparison + tools
pytest tests/comparison/            # в полном окружении
```
