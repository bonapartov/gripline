"""Админские SEO-настройки, robots/llms из БД, noindex служебных страниц."""
import pytest
from django.test import Client
from django.test import RequestFactory
from wagtail.models import Locale
from wagtail.models import Page
from wagtail.models import Site

from website.context_processors import seo_site
from website.models import ChampionshipPage
from website.models import SeasonArchivePage
from website.models import SeoAdvancedSettings
from website.seo_meta import brand_name
from website.seo_meta import team_seo


@pytest.fixture
def site(db):
    Locale.objects.get_or_create(language_code='ru')
    root = Page.add_root(title='Root', slug='root')
    return Site.objects.create(hostname='testserver', root_page=root, is_default_site=True)


@pytest.mark.django_db
def test_service_paths_get_noindex_context():
    rf = RequestFactory()
    for path in ('/search/', '/accounts/login/', '/ads/', '/ads/12/'):
        assert seo_site(rf.get(path)).get('seo_noindex') is True
    assert 'seo_noindex' not in seo_site(rf.get('/news/'))


@pytest.mark.django_db
def test_robots_txt_default_and_custom(site):
    SeoAdvancedSettings.objects.filter(pk=1).delete()
    resp = Client().get('/robots.txt')
    assert resp.status_code == 200
    body = resp.content.decode()
    assert resp['Content-Type'].startswith('text/plain')
    assert 'Disallow: /admin/' in body
    assert 'Sitemap: http://testserver/sitemap.xml' in body

    SeoAdvancedSettings.objects.update_or_create(
        pk=1, defaults={'robots_txt': 'User-agent: *\nDisallow: /secret/'}
    )
    body = Client().get('/robots.txt').content.decode()
    assert 'Disallow: /secret/' in body
    assert 'Sitemap: http://testserver/sitemap.xml' in body


@pytest.mark.django_db
def test_llms_txt_generated_and_disabled(site):
    SeoAdvancedSettings.objects.update_or_create(
        pk=1,
        defaults={'site_name': 'Test Kart', 'site_description': 'Картинг-статистика',
                  'llms_enabled': True, 'llms_txt': ''},
    )
    resp = Client().get('/llms.txt')
    assert resp.status_code == 200
    body = resp.content.decode()
    assert body.startswith('# Test Kart')
    assert 'http://testserver/news/' in body

    SeoAdvancedSettings.objects.filter(pk=1).update(llms_enabled=False)
    assert Client().get('/llms.txt').status_code == 404


@pytest.mark.django_db
def test_brand_name_comes_from_settings():
    SeoAdvancedSettings.objects.update_or_create(
        pk=1, defaults={'site_name': 'Картинг-портал'}
    )
    assert brand_name(object()) == 'Картинг-портал'
    assert brand_name(None) == 'Gripline'


@pytest.mark.django_db
def test_team_without_data_gets_non_empty_description():
    from website.models import Team

    team = Team.objects.create(name='Новая команда', slug='new-team')
    seo = team_seo(team, None)
    assert len(seo['description']) > 40
    assert 'Состав, результаты' in seo['description']


@pytest.mark.django_db
def test_ads_list_renders_title_h1_and_noindex(site):
    resp = Client().get('/ads/')
    assert resp.status_code == 200
    html = resp.content.decode()
    assert '<title>Объявления' in html
    assert '<h1' in html
    assert 'noindex, follow' in html


@pytest.mark.django_db
def test_season_archive_has_own_canonical_and_h1(site):
    archive = site.root_page.add_child(instance=SeasonArchivePage(
        title='Чемпионаты', slug='championships', live=True,
    ))
    archive.add_child(instance=ChampionshipPage(
        title='Кубок', slug='kubok', live=True,
    ))
    resp = Client().get('/championships/')
    assert resp.status_code == 200
    html = resp.content.decode()
    assert '<title>Чемпионаты' in html
    assert 'canonical" href="http://testserver/championships/"' in html
    assert 'canonical" href="http://testserver/championships/kubok/"' not in html
    assert html.count('<h1') == 1


@pytest.mark.django_db
def test_weights_and_team_ratings_are_full_pages(site):
    for url, marker in (
        ('/weights-table/', 'Веса контекстной модели'),
        ('/team-ratings/', 'Командный рейтинг'),
    ):
        resp = Client().get(url)
        assert resp.status_code == 200, url
        html = resp.content.decode()
        assert '<html' in html, url
        assert '<title>' in html, url
        assert marker in html, url
        # Шапка и подвал — общие блоки базового шаблона страницы.
        assert '<nav class="navbar' in html, url
        assert '<footer' in html, url


@pytest.mark.django_db
def test_indexnow_key_file_served_only_for_matching_key(site):
    SeoAdvancedSettings.objects.update_or_create(
        pk=1, defaults={'indexnow_key': 'abc123def456', 'indexnow_enabled': True}
    )
    resp = Client().get('/abc123def456.txt')
    assert resp.status_code == 200
    assert resp.content.decode() == 'abc123def456'
    assert Client().get('/wrong-key.txt').status_code == 404
