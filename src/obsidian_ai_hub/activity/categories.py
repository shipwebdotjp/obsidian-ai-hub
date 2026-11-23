# Legacy fixed taxonomy. Runtime planner and activity categories are
# user-managed in the ``categories`` table; the seed values live in
# ``planner/category_defaults.py``. This module remains only for historical
# imports and is not used by the classifier.
#
# ``ACTIVITY_CATEGORIES`` is the taxonomy used by screen-activity observation
# and its dashboard. Life categories are added only to the planner taxonomy:
# naps, meals, bathing, and getting ready cannot be inferred from screen
# content, so passing them to the activity classifier would invite false
# labels.
ACTIVITY_CATEGORIES = [
    "開発",
    "調査・リサーチ",
    "事務・記録",
    "コミュニケーション",
    "インプット・読書",
    "創作・執筆",
    "学習",
    "趣味・休憩",
    "その他",
]

LIFE_CATEGORIES = [
    "睡眠・昼寝",
    "食事",
    "入浴",
    "身支度",
]

# Planner records, plans, and templates use the wider list. "その他" stays
# last so the select options read naturally.
PLANNER_CATEGORIES = [
    "開発",
    "調査・リサーチ",
    "事務・記録",
    "コミュニケーション",
    "インプット・読書",
    "創作・執筆",
    "学習",
    "趣味・休憩",
    *LIFE_CATEGORIES,
    "その他",
]
