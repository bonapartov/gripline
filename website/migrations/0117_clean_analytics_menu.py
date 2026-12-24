"""Чистим меню «Аналитика»: убираем шинный анализ и двигатели как разделы,
уточняем название пункта сравнения пилотов.

menu_items — JSONB-поле StreamField, поэтому правим сырой JSON через SQL:
историческая модель в миграции не знает блоков StreamField и при сохранении
через ORM обнулила бы меню.
"""

import json

from django.db import migrations


def clean_analytics_menu(apps, schema_editor):
    connection = schema_editor.connection
    with connection.cursor() as cursor:
        cursor.execute("SELECT id, menu_items::text FROM coderedcms_navbar")
        rows = cursor.fetchall()

    for navbar_id, raw in rows:
        items = json.loads(raw or '[]')
        cleaned = []
        for item in items:
            value = item.get('value') or {}
            sub_links = value.get('sub_links') or []
            if sub_links:
                new_sub_links = []
                for sub in sub_links:
                    sub_value = sub.get('value') or {}
                    if sub_value.get('link') == '/tyre-analysis/':
                        continue
                    if (sub_value.get('link') == '/compare-drivers/'
                            and sub_value.get('display_text') == 'Сравнение'):
                        sub_value['display_text'] = 'Сравнение пилотов'
                        sub = {**sub, 'value': sub_value}
                    new_sub_links.append(sub)
                value['sub_links'] = new_sub_links
                item = {**item, 'value': value}

            # Пункт «Двигатели» (страница «Список двигателей») больше не нужен
            if (item.get('type') == 'page_link'
                    and value.get('display_text') == 'Двигатели'):
                continue
            if value.get('link') in ('/tyre-analysis/', '/engine-list/'):
                continue
            cleaned.append(item)

        with connection.cursor() as cursor:
            cursor.execute(
                "UPDATE coderedcms_navbar SET menu_items = %s::jsonb WHERE id = %s",
                [json.dumps(cleaned, ensure_ascii=False), navbar_id],
            )


class Migration(migrations.Migration):

    dependencies = [
        ('website', '0116_delete_engineindexpage'),
        ('coderedcms', '0001_initial'),
    ]

    operations = [
        migrations.RunPython(clean_analytics_menu, migrations.RunPython.noop),
    ]
