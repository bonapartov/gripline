# Аналитический модуль для картинговой статистики

## Структура проекта

- `core/` — загрузка данных из Django ORM в pandas (`data_loader.py`), правила допуска строк (`results.py`), оценка моделей (`evaluation.py`), препроцессинг (`preprocessing.py`); `preprocessing.py` и `evaluation.py` в прод-пути не используются.
- `bradley_terry/` — Bradley-Terry с Lasso-регуляризацией (`BradleyTerryLasso`).
- `pagerank/` — модифицированный взвешенный PageRank (`ModifiedPageRank`, `calculate_pagerank_by_class`).
- `ensemble/` — ансамбль Bradley-Terry + PageRank (`EnsembleRanking`, `calculate_ensemble_by_class`).
- `context/` — контекстная модель с погодой, шинами и трассой (`ContextAwareBradleyTerry`, `train_context_model_by_class`).
- `tests/` — тесты моделей.

Прод-точка входа — команда Django `website/management/commands/update_ratings.py`
(модели `bt`, `pr`, `ensemble`, `context` или `all`); параметры берутся из
`website.models.AnalyticsSettings`. Команда `update_all_analytics` дополнительно
пересчитывает турнирные таблицы, рекорды трасс и кэш Пульса.

## Использование

```bash
python manage.py update_ratings --entity driver --model bt
python manage.py update_ratings --entity chassis --model all
python manage.py update_all_analytics --entity all --model all
```
