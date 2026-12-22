"""Картинки шасси для приложения: админка (загрузка, классы, колёса), справочник, публикация."""
import io

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from PIL import Image

from website.models import AppChassisImage
from website.models import RaceClass
from website.setupkart import catalog
from website.setupkart import chassis_images


@pytest.fixture(autouse=True)
def _media(settings, tmp_path, db):
    settings.MEDIA_ROOT = str(tmp_path)
    settings.BASE_URL = 'https://gripline.example'
    from wagtail.models import Collection
    if not Collection.get_first_root_node():
        Collection.add_root(name='Root')


def png(w=1000, h=1450):
    buf = io.BytesIO()
    Image.new('RGBA', (w, h), (0, 0, 0, 0)).save(buf, 'PNG')
    return SimpleUploadedFile('kart.png', buf.getvalue(), content_type='image/png')


def post(admin_client, url, **data):
    body = {'name': 'Взрослое', 'sort_order': 0, 'front_x': '', 'front_y': '', 'rear_x': '', 'rear_y': ''}
    body.update(data)
    return admin_client.post(url, body)


@pytest.mark.django_db
def test_pages_open(admin_client):
    assert admin_client.get('/admin/setupkart/chassis-images/').status_code == 200
    assert admin_client.get('/admin/setupkart/chassis-images/new/').status_code == 200


@pytest.mark.django_db
def test_create_with_image_classes_and_wheels_goes_to_catalog(admin_client):
    senior = RaceClass.objects.create(name='RM Senior')
    ok = RaceClass.objects.create(name='ОК')
    r = post(admin_client, '/admin/setupkart/chassis-images/new/', image_file=png(), classes=[senior.pk, ok.pk],
             front_x='0.17', front_y='0.32', rear_x='0.13', rear_y='0.81')
    assert r.status_code == 302
    c = AppChassisImage.objects.get()
    assert c.ready and c.image.width == 1000
    assert set(c.race_classes.values_list('name', flat=True)) == {'RM Senior', 'ОК'}
    assert admin_client.get(f'/admin/setupkart/chassis-images/{c.pk}/').status_code == 200

    item = catalog.build_payload()['chassis_images'][0]
    assert item['url'].startswith('https://gripline.example/') and item['url'].endswith('.webp')
    assert item['front'] == {'x': 0.17, 'y': 0.32} and item['rear'] == {'x': 0.13, 'y': 0.81}
    assert set(item['race_class_names']) == {'RM Senior', 'ОК'}
    assert catalog.validation_errors() == []


@pytest.mark.django_db
def test_class_moves_from_other_type_and_unchecked_class_is_released(admin_client):
    rc = RaceClass.objects.create(name='Мини')
    kids = AppChassisImage.objects.create(name='Детское')
    rc.app_chassis_image = kids
    rc.save()
    post(admin_client, '/admin/setupkart/chassis-images/new/', name='Мини', classes=[rc.pk])
    mini = AppChassisImage.objects.get(name='Мини')
    rc.refresh_from_db()
    assert rc.app_chassis_image == mini
    post(admin_client, f'/admin/setupkart/chassis-images/{mini.pk}/', name='Мини', classes=[])
    rc.refresh_from_db()
    assert rc.app_chassis_image is None


@pytest.mark.django_db
def test_form_checks(admin_client):
    url = '/admin/setupkart/chassis-images/new/'
    r = post(admin_client, url, front_x='0.2', front_y='0.3')
    assert 'Отметьте оба колеса' in r.content.decode()
    r = post(admin_client, url, front_x='0.2', front_y='0.8', rear_x='0.2', rear_y='0.3')
    assert 'Переднее колесо должно быть выше' in r.content.decode()
    r = post(admin_client, url, image_file=SimpleUploadedFile('a.png', b'not an image'))
    assert 'Не удалось прочитать картинку' in r.content.decode()
    AppChassisImage.objects.create(name='Взрослое')
    assert 'Такой тип уже есть' in post(admin_client, url, name='взрослое').content.decode()


@pytest.mark.django_db
def test_assigned_but_not_calibrated_blocks_publish_and_is_not_sent(admin_client):
    rc = RaceClass.objects.create(name='KZ2')
    post(admin_client, '/admin/setupkart/chassis-images/new/', name='KZ', image_file=png(), classes=[rc.pk])
    assert chassis_images.payload() == []
    assert any('не отмечены колёса' in e for e in catalog.validation_errors())


@pytest.mark.django_db
def test_delete_releases_classes(admin_client):
    c = AppChassisImage.objects.create(name='Взрослое')
    rc = RaceClass.objects.create(name='ОК', app_chassis_image=c)
    admin_client.post(f'/admin/setupkart/chassis-images/{c.pk}/delete/')
    rc.refresh_from_db()
    assert rc.app_chassis_image is None and not AppChassisImage.objects.exists()


@pytest.mark.django_db
def test_menu_items_present(admin_client):
    html = admin_client.get('/admin/setupkart/chassis-images/').content.decode()
    assert 'Картинки шасси' in html


@pytest.mark.django_db
def test_help_image_goes_to_catalog(admin_client):
    from wagtail.images import get_image_model
    from wagtail.models import Collection

    from website.models import AppHelpImage
    img = get_image_model()(title='колонка', file=png(600, 900), collection=Collection.get_first_root_node())
    img.save()
    AppHelpImage.objects.create(key='steering_column_hole', image=img)
    AppHelpImage.objects.create(key='needle_position', image=img)  # игла слева от «Положение иглы» (09.10.2026)
    help_images = catalog.build_payload()['help_images']
    assert set(help_images) == {'steering_column_hole', 'needle_position'}
    assert help_images['steering_column_hole']['url'].endswith('.webp')
    assert admin_client.get('/admin/website/apphelpimage/').status_code == 200


@pytest.mark.django_db
def test_tyre_compounds_go_to_catalog_in_order_with_photo(admin_client):
    from wagtail.images import get_image_model
    from wagtail.models import Collection

    from website.models import AppTyreCompound
    from website.models import TyreBrand
    img = get_image_model()(title='мягкая', file=png(800, 800), collection=Collection.get_first_root_node())
    img.save()
    vega = TyreBrand.objects.create(name='Vega', live=True, show_in_app=True)
    AppTyreCompound.objects.create(brand=vega, name='Средняя', sort_order=1)
    AppTyreCompound.objects.create(brand=vega, name='Мягкая', image=img, sort_order=0)
    AppTyreCompound.objects.create(brand=vega, name='Дождь', kind='wet', sort_order=2)
    TyreBrand.objects.create(name='MG', live=True, show_in_app=True)

    brands = {b['name']: b for b in catalog.build_payload()['tyre_brands']}
    assert brands['MG']['compounds'] == []
    comp = brands['Vega']['compounds']
    assert [(c['name'], c['kind']) for c in comp] == [('Мягкая', 'slick'), ('Средняя', 'slick'), ('Дождь', 'wet')]
    assert comp[0]['image']['url'].startswith('https://gripline.example/') and comp[0]['image']['url'].endswith('.webp')
    assert max(comp[0]['image']['width'], comp[0]['image']['height']) <= 320
    assert comp[1]['image'] is None
    assert catalog.validation_errors() == []

    AppTyreCompound.objects.create(brand=vega, name='мягкая ', sort_order=3)
    assert any('Vega' in e and 'дважды' in e for e in catalog.validation_errors())

    html = admin_client.get(f'/admin/website/tyrebrand/edit/{vega.pk}/').content.decode()
    assert 'Приложение' in html and 'Состав' in html


@pytest.mark.django_db
def test_carburetor_image_goes_to_engine_payload():
    """Картинка карбюратора у двигателя (вкладка «Приложение») — в справочнике у этого двигателя (09.10.2026)."""
    from wagtail.images import get_image_model
    from wagtail.models import Collection

    from website.models import Engine
    from website.tests.test_setupkart_catalog import rotax_seeded
    engine = rotax_seeded()
    assert catalog.build_payload()['engines'][0]['carburetor_image'] is None
    img = get_image_model()(title='карбюратор', file=png(1600, 1200), collection=Collection.get_first_root_node())
    img.save()
    Engine.objects.filter(pk=engine.pk).update(app_carburetor_image=img)
    pic = catalog.build_payload()['engines'][0]['carburetor_image']
    assert pic['url'].endswith('.webp') and (pic['width'], pic['height']) == (1000, 750)
