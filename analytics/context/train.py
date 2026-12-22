# -*- coding: utf-8 -*-
"""
Обучение двухэтапной контекстной модели для разных классов.
"""

import logging
import math
from datetime import date as date_type
from typing import Dict
from typing import Optional
from typing import Tuple

import numpy as np
import pandas as pd

from analytics.context.weather_model import ContextAwareBradleyTerry
from analytics.core.data_loader import DataLoader
from analytics.core.results import ranked_rows


logger = logging.getLogger(__name__)


def train_context_model_by_class(
    data_loader: DataLoader,
    entity_type: str = 'driver',
    alpha: float = 0.1,
    settings=None,
    bt_ratings_by_class: Optional[Dict[int, Dict]] = None,
) -> Tuple[Dict[int, np.ndarray], Dict[int, np.ndarray]]:
    """
    Обучает двухэтапную контекстную модель для каждого класса.

    Этап 1: BT-рейтинги берутся из bt_ratings_by_class (уже посчитаны).
    Этап 2: Логистическая регрессия на 5 признаках (bt_diff + 4 контекста).

    Args:
        data_loader: загрузчик данных
        entity_type: 'driver' или 'chassis'
        alpha: коэффициент регуляризации
        settings: экземпляр AnalyticsSettings
        bt_ratings_by_class: dict {class_id: {entity_id: score}} — BT-рейтинги

    Returns:
        tuple: (context_weights_by_class, bt_coef_by_class)
               context_weights_by_class: {class_id: np.ndarray([temp, precip, tyre, track])}
    """
    from website.models import RaceClass

    df_races = data_loader.df_races
    if df_races is None:
        data_loader.load_all_data()
        df_races = data_loader.df_races

    classes = RaceClass.objects.all()
    today = date_type.today()

    min_races = settings.min_races_context if settings is not None else 10
    min_comparisons = settings.min_comparisons_context if settings is not None else 20

    # context_weights_by_class хранит веса контекста для каждого класса
    context_weights_by_class = {}
    # ratings_by_class возвращает BT-рейтинги (из bt_ratings_by_class или пустые)
    ratings_by_class = {}

    for race_class in classes:
        class_id = race_class.id
        logger.info(f"Контекстная модель для класса {race_class.name} (ID: {class_id})")

        df_class = ranked_rows(df_races[df_races['class_id'] == class_id])

        if len(df_class) < min_races:
            logger.info(f"  Недостаточно данных для класса {class_id}")
            continue

        # BT-рейтинги для этого класса
        bt_ratings = (bt_ratings_by_class or {}).get(class_id, {})

        comparisons = []

        for group_id, group in df_class.groupby('group_id'):
            if len(group) < 2:
                continue

            group = group.sort_values('position')

            temp = float(group['temperature'].iloc[0]) if 'temperature' in group.columns else 0.0
            if pd.isna(temp):
                temp = 0.0

            precip = float(group['precipitation'].iloc[0]) if 'precipitation' in group.columns else 0.0
            if pd.isna(precip):
                precip = 0.0

            tyre = group['tyre_id'].iloc[0] if 'tyre_id' in group.columns else 0
            tyre = 0 if pd.isna(tyre) else int(tyre)

            track = group['track_id'].iloc[0] if 'track_id' in group.columns else 0
            track = 0 if pd.isna(track) else int(track)

            temporal_weight = 1.0
            if settings is not None:
                race_date = group['date'].iloc[0] if 'date' in group.columns else None
                if race_date is not None:
                    if hasattr(race_date, 'date'):
                        race_date = race_date.date()
                    days = (today - race_date).days
                    lam = settings.lambda_active  # одна кривая для всех гонок (18.10.2026)
                    temporal_weight = math.exp(-lam * days / 365)

            for i, row_i in group.iterrows():
                for j, row_j in group.iterrows():
                    if i == j:
                        continue

                    if row_i['position'] < row_j['position']:
                        winner = row_i[f'{entity_type}_id']
                        loser = row_j[f'{entity_type}_id']
                    else:
                        winner = row_j[f'{entity_type}_id']
                        loser = row_i[f'{entity_type}_id']

                    pos_diff = abs(row_i['position'] - row_j['position'])
                    weight = (1.0 / (1.0 + pos_diff)) * temporal_weight

                    comparisons.append({
                        'entity_1_id': winner,
                        'entity_2_id': loser,
                        'winner_id': winner,
                        'loser_id': loser,
                        'weight': weight,
                        'temperature': temp,
                        'precipitation': precip,
                        'tyre_id': tyre,
                        'track_id': track,
                    })

        if len(comparisons) < min_comparisons:
            logger.info(f"  Недостаточно сравнений для класса {class_id}")
            continue

        df_comp = pd.DataFrame(comparisons).fillna(0)
        logger.info(f"  Сравнений: {len(df_comp)}, признаков модели: 5 (bt_diff + 4 контекста)")

        model = ContextAwareBradleyTerry(alpha=alpha)
        model.fit(df_comp, bt_ratings=bt_ratings)

        # Сохраняем BT-рейтинги как рейтинги класса (из предобученного BT)
        ratings_by_class[class_id] = bt_ratings

        if model.context_weights_ is not None:
            context_weights_by_class[class_id] = model.context_weights_
            logger.info(f"  Веса: temp={model.context_weights_[0]:.3f}, "
                        f"precip={model.context_weights_[1]:.3f}, "
                        f"tyre={model.context_weights_[2]:.3f}, "
                        f"track={model.context_weights_[3]:.3f}")

        logger.info(f"  Рейтингов в классе: {len(bt_ratings)}")

    return ratings_by_class, context_weights_by_class
