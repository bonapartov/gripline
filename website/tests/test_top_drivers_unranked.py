from datetime import date
from datetime import timedelta

import pytest
from wagtail.models import Locale
from wagtail.models import Page
from wagtail.models import Site

from website.models import AnalyticsSettings
from website.models import Driver
from website.models import RaceClass


@pytest.mark.django_db
def test_public_rating_explains_unranked_without_changing_places(client):
    Locale.objects.get_or_create(language_code='ru')
    Site.objects.create(hostname='testserver', root_page=Page.add_root(title='Test'), is_default_site=True)
    klass = RaceClass.objects.create(name='РМ Юниор')
    other = RaceClass.objects.create(name='РМ Мини')
    settings = AnalyticsSettings.get()
    settings.min_starts_display = 3
    settings.inactive_threshold_days = 365
    settings.save()

    def driver(slug, starts, old=False, race_class=klass):
        return Driver.objects.create(first_name='Пилот', last_name=slug, slug=slug, rating_by_class={
            str(race_class.pk): {'starts': starts, 'score': 1, 'last_race_date': (
                date.today() - timedelta(days=400 if old else 1)).isoformat()},
        })

    ranked = [driver(f'experienced-{i}', 3) for i in range(5)]
    rookie = driver('rookie', 2)
    driver('inactive', 4, old=True)
    outsider = driver('other-class', 2, race_class=other)
    response = client.get('/top/drivers/', {'class': klass.pk, 'highlight': rookie.slug})
    assert response.status_code == 200
    html = response.content.decode()
    assert 'Пилоты без места в рейтинге' in html
    top, extra = html.split('id="unranked-drivers"', 1)
    assert '/drivers/rookie/' not in top and '/drivers/inactive/' not in top
    assert '/drivers/rookie/' in extra and '2 из 3 стартов для рейтинга' in extra
    assert '/drivers/inactive/' in extra and 'Давно не выступал в этом классе' in extra
    assert f'/drivers/{outsider.slug}/' not in html
    assert {d.pk for d in response.context['drivers']} == {d.pk for d in ranked}
    assert [d.rank for d in response.context['drivers']] == [1, 2, 3, 4, 5]
    assert '<details id="unranked-drivers" class="mt-4" open>' in html

    # The threshold is disabled for a small class; do not put its active driver into the extra list.
    response = client.get('/top/drivers/', {'class': other.pk})
    assert outsider.pk in {d.pk for d in response.context['drivers']}
    assert 'id="unranked-drivers"' not in response.content.decode()
