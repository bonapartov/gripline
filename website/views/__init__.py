"""Вью сайта по разделам.

Пакет сохраняет прежний импорт `website.views`: все публичные и служебные
имена реэкспортируются из доменных модулей, поэтому URL-маршруты, сервисы и
тесты продолжают работать без изменений.
"""
from .common import *  # noqa: F401,F403

# Служебные помощники: звёздочный импорт имена с подчёркиванием не переносит.
from .common import _compute_driver_current_teams  # noqa: E402
from .common import _get_current_team_driver_ids  # noqa: E402
from .public import *  # noqa: F401,F403
from .ratings import *  # noqa: F401,F403
from .ratings import _career_stat_percentiles  # noqa: E402
from .ratings import _class_ranking_entries  # noqa: E402
from .ratings import _class_stat_percentiles  # noqa: E402
from .ratings import _compute_all_track_records  # noqa: E402
from .ratings import _compute_driver_track_records_live  # noqa: E402
from .ratings import _compute_form_trend  # noqa: E402
from .ratings import _get_driver_best_title  # noqa: E402
from .ratings import _get_driver_career_highlights  # noqa: E402
from .ratings import _get_driver_class_ratings  # noqa: E402
from .ratings import _get_driver_track_records  # noqa: E402
from .ratings import _nearby_class_rivals  # noqa: E402
from .ratings import _quantile  # noqa: E402
from .ratings import _rating_inactive  # noqa: E402
from .ratings import _track_record_row  # noqa: E402
from .snippets import *  # noqa: F401,F403
from .staff import *  # noqa: F401,F403
from .stats import *  # noqa: F401,F403
from .subscription import *  # noqa: F401,F403
