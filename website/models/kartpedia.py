"""Kartpedia: редакторские страницы классов и сезонные регламенты."""

from coderedcms.models import CoderedWebPage
from django import forms
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import Q
from django.http import Http404
from django.utils.text import slugify
from modelcluster.fields import ParentalKey
from modelcluster.fields import ParentalManyToManyField
from unidecode import unidecode
from wagtail.admin.panels import FieldPanel
from wagtail.admin.panels import FieldRowPanel
from wagtail.admin.panels import HelpPanel
from wagtail.admin.panels import InlinePanel
from wagtail.admin.panels import MultiFieldPanel
from wagtail.models import Orderable
from wagtailseo.models import SeoType

from .pages import TransliteratedSlugMixin


class KartSize(models.Model):
    name = models.CharField("Название", max_length=100, unique=True)
    slug = models.SlugField("Slug", max_length=120, unique=True, blank=True)
    description = models.TextField("Описание", blank=True)

    panels = [
        FieldPanel("name"),
        FieldPanel("slug"),
        FieldPanel("description"),
    ]

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = slugify(unidecode(self.name))
        super().save(*args, **kwargs)

    def __str__(self):
        return self.name

    class Meta:
        verbose_name = "Тип карта"
        verbose_name_plural = "Типы картов"
        ordering = ["name"]


class KartpediaIndexPage(TransliteratedSlugMixin, CoderedWebPage):
    parent_page_types = ["website.HomePage"]
    subpage_types = ["website.KartpediaClassIndexPage"]
    template = "coderedcms/pages/kartpedia_index_page.html"

    class Meta:
        verbose_name = "Kartpedia"
        verbose_name_plural = "Kartpedia"

    def get_context(self, request, *args, **kwargs):
        context = super().get_context(request, *args, **kwargs)
        context["class_index"] = KartpediaClassIndexPage.objects.live().public().child_of(self).first()
        context["class_pages"] = (
            KartpediaClassPage.public_pages()
            .descendant_of(self)
            .select_related("race_class", "race_class__kart_size")
            .order_by("race_class__sort_order", "race_class__name")
        )
        return context


class KartpediaClassIndexPage(TransliteratedSlugMixin, CoderedWebPage):
    parent_page_types = ["website.KartpediaIndexPage"]
    subpage_types = ["website.KartpediaClassPage"]
    template = "coderedcms/pages/kartpedia_class_index_page.html"

    class Meta:
        verbose_name = "Kartpedia: классы"
        verbose_name_plural = "Kartpedia: классы"

    def get_context(self, request, *args, **kwargs):
        from website.services.kartpedia import class_ids_for_championship

        from .pages import ChampionshipPage

        context = super().get_context(request, *args, **kwargs)
        classes = KartpediaClassPage.public_pages().child_of(self).select_related(
            "race_class", "race_class__kart_size"
        )

        query = request.GET.get("q", "").strip()
        size_slug = request.GET.get("size", "").strip()
        championship_id = request.GET.get("champ", "").strip()
        selected_championship = None

        if query:
            classes = classes.filter(race_class__name__icontains=query)
        if size_slug:
            classes = classes.filter(race_class__kart_size__slug=size_slug)
        if championship_id.isdigit():
            selected_championship = ChampionshipPage.objects.live().public().filter(pk=championship_id).first()
            if selected_championship:
                classes = classes.filter(
                    race_class_id__in=class_ids_for_championship(selected_championship)
                )
            else:
                classes = classes.none()

        context.update({
            "class_pages": classes.order_by("race_class__sort_order", "race_class__name"),
            "kart_sizes": KartSize.objects.all(),
            "championships": ChampionshipPage.objects.live().public().order_by("title"),
            "query": query,
            "selected_size": size_slug,
            "selected_championship": selected_championship,
        })
        return context


class KartpediaClassPage(TransliteratedSlugMixin, CoderedWebPage):
    parent_page_types = ["website.KartpediaClassIndexPage"]
    subpage_types = []
    template = "coderedcms/pages/kartpedia_class_page.html"
    seo_content_type = SeoType.ARTICLE

    race_class = models.OneToOneField(
        "website.RaceClass",
        on_delete=models.PROTECT,
        related_name="kartpedia_page",
        verbose_name="Класс из реестра",
        help_text="Используется существующий класс: результаты, рейтинги и идентификатор не дублируются.",
    )
    summary = models.TextField(
        "Краткое описание",
        blank=True,
        help_text="Один-два абзаца для карточки, начала страницы и описания в поиске.",
    )
    related_articles = ParentalManyToManyField(
        "website.ArticlePage",
        blank=True,
        related_name="kartpedia_classes",
        verbose_name="Статьи Матчасти",
    )

    content_panels = CoderedWebPage.content_panels + [
        FieldPanel("race_class"),
        FieldPanel("summary"),
        MultiFieldPanel([
            HelpPanel(content=(
                "Черновик можно сохранить без правил. Для публикации нужна актуальная запись "
                "с датой проверки и источником. Пустые характеристики не заполняются предположениями."
            )),
            InlinePanel("season_rules", label="Регламент класса на сезон"),
        ], heading="Сезонные регламенты"),
        InlinePanel("class_transitions", label="Рекомендуемые переходы"),
        FieldPanel("related_articles", widget=forms.CheckboxSelectMultiple),
    ]

    class Meta:
        verbose_name = "Kartpedia: класс"
        verbose_name_plural = "Kartpedia: классы"

    @classmethod
    def public_pages(cls):
        verified_rule = ClassSeasonRule.objects.filter(
            page=models.OuterRef("pk"),
            is_current=True,
            verified_at__isnull=False,
        ).filter(
            Q(source_document__isnull=False) | Q(source_url__gt="")
        )
        return (
            cls.objects.live().public()
            .filter(race_class__app_only=False)
            .filter(models.Exists(verified_rule))
        )

    @property
    def has_verified_current_rule(self):
        return any(rule.is_verified_current for rule in self._fetch_season_rules())

    @property
    def is_kartpedia_public(self):
        """Публичность: класс не «только для приложения» и есть проверенный
        актуальный регламент. Та же выборка, что у public_pages()."""
        return (
            bool(self.race_class_id)
            and not self.race_class.app_only
            and self.has_verified_current_rule
        )

    def _fetch_season_rules(self):
        """Свежий список регламентов со связанными объектами.

        Без кэша на инстансе: используется в проверке публикации (hook), где
        регламенты только что сохранены инлайнами и кэш был бы устаревшим.
        """
        return list(
            self.season_rules.select_related(
                "championship", "engine", "tyre", "source_document"
            )
        )

    def _all_season_rules(self):
        """Регламенты для вывода — одним запросом, с кэшем на инстансе.

        current_rules и archived_rules не должны повторно ходить в БД.
        """
        rules = getattr(self, "_season_rules_cache", None)
        if rules is None:
            rules = self._fetch_season_rules()
            self._season_rules_cache = rules
        return rules

    @property
    def current_rules(self):
        return sorted(
            (rule for rule in self._all_season_rules() if rule.is_verified_current),
            key=lambda rule: (rule.championship.title if rule.championship else "", -rule.season),
        )

    @property
    def archived_rules(self):
        return sorted(
            (
                rule for rule in self._all_season_rules()
                if rule.has_verified_source and not rule.is_current
            ),
            key=lambda rule: (rule.championship.title if rule.championship else "", -rule.season),
        )

    @property
    def seo_description(self):
        if super().seo_description:
            return super().seo_description
        if self.summary:
            return self.summary[:300]
        return f"{self.race_class.name}: правила по сезонам, чемпионаты, рейтинг и материалы GripLine."

    def serve(self, request, *args, **kwargs):
        if not self.is_kartpedia_public:
            raise Http404
        return super().serve(request, *args, **kwargs)

    def get_sitemap_urls(self, request=None):
        if not self.is_kartpedia_public:
            return []
        return super().get_sitemap_urls(request=request)

    def get_context(self, request, *args, **kwargs):
        from website.services.kartpedia import _public_result_events
        from website.services.kartpedia import championships_for_class
        from website.services.kartpedia import class_stats
        from website.services.kartpedia import rating_for_class
        from website.services.kartpedia import stages_for_class

        context = super().get_context(request, *args, **kwargs)
        if not self.race_class_id:
            # Превью новой страницы: Wagtail ослабляет обязательные поля, а класс
            # ещё не выбран. Отдаём пустой контекст вместо RelatedObjectDoesNotExist.
            context.update({
                "current_rules": [],
                "archived_rules": [],
                "championships": [],
                "stages": [],
                "rating_entries": [],
                "class_stats": {"starts": 0, "pilots": 0},
                "transitions": [],
                "articles": [],
            })
            return context
        public_pages = {
            page.race_class_id: page
            for page in self.public_pages().only(
                "id", "race_class", "url_path", "slug", "title"
            )
        }
        transitions = []
        for transition in self.class_transitions.all().select_related("to_class"):
            target_page = public_pages.get(transition.to_class_id)
            if target_page:
                transitions.append({
                    "to_class": transition.to_class,
                    "note": transition.note,
                    "page": target_page,
                })

        events = _public_result_events(self.race_class)
        context.update({
            "current_rules": self.current_rules,
            "archived_rules": self.archived_rules,
            "championships": championships_for_class(self.race_class, events),
            "stages": stages_for_class(self.race_class, events)[:12],
            "rating_entries": rating_for_class(self.race_class)[:5],
            "class_stats": class_stats(self.race_class, events),
            "transitions": transitions,
            "articles": self.related_articles.live().public().order_by("-first_published_at"),
        })
        return context


class ClassSeasonRule(Orderable):
    page = ParentalKey(
        KartpediaClassPage,
        on_delete=models.CASCADE,
        related_name="season_rules",
    )
    season = models.PositiveSmallIntegerField(
        "Сезон",
        validators=[MinValueValidator(2000), MaxValueValidator(2100)],
    )
    championship = models.ForeignKey(
        "website.ChampionshipPage",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="kartpedia_class_rules",
        verbose_name="Чемпионат / серия",
        help_text="Пусто — общее правило класса. Если нормы серии отличаются, создайте для неё отдельную запись.",
    )
    is_current = models.BooleanField(
        "Актуальный регламент",
        default=False,
        help_text="Отмечается вручную после проверки. Для архивной записи галочку снимите.",
    )
    age_rule = models.TextField(
        "Возрастное правило",
        blank=True,
        help_text="Точная формулировка: возраст, год рождения и контрольная дата, если они есть в источнике.",
    )
    min_weight_kg = models.DecimalField(
        "Минимальный вес с пилотом, кг",
        max_digits=5,
        decimal_places=1,
        null=True,
        blank=True,
        help_text="Только для Kartpedia. Поле веса RaceClass и SetupKart эта запись не меняет.",
    )
    engine = models.ForeignKey(
        "website.Engine",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="kartpedia_class_rules",
        verbose_name="Двигатель",
    )
    tyre = models.ForeignKey(
        "website.Tyre",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="kartpedia_class_rules",
        verbose_name="Шины",
    )
    source_document = models.ForeignKey(
        "wagtaildocs.Document",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="kartpedia_class_rules",
        verbose_name="Документ-источник",
    )
    source_url = models.URLField("Ссылка на источник", blank=True)
    verified_at = models.DateField("Дата проверки", null=True, blank=True)
    notes = models.TextField("Примечания", blank=True)

    panels = [
        FieldRowPanel([
            FieldPanel("season"),
            FieldPanel("championship"),
            FieldPanel("is_current"),
        ]),
        FieldPanel("age_rule"),
        FieldRowPanel([
            FieldPanel("min_weight_kg"),
            FieldPanel("engine"),
            FieldPanel("tyre"),
        ]),
        FieldRowPanel([
            FieldPanel("source_document"),
            FieldPanel("source_url"),
            FieldPanel("verified_at"),
        ]),
        FieldPanel("notes"),
    ]

    @property
    def has_verified_source(self):
        return bool(self.verified_at and (self.source_document_id or self.source_url))

    @property
    def is_verified_current(self):
        return self.is_current and self.has_verified_source

    def clean(self):
        super().clean()
        if self.verified_at and not (self.source_document_id or self.source_url):
            raise ValidationError("Для проверенного регламента нужен документ или ссылка на источник.")

    def __str__(self):
        championship = self.championship.title if self.championship else "Общие правила"
        return f"{self.page.race_class.name} — {self.season}, {championship}"

    class Meta(Orderable.Meta):
        verbose_name = "Регламент класса на сезон"
        verbose_name_plural = "Регламенты классов по сезонам"
        constraints = [
            models.UniqueConstraint(
                fields=["page", "season", "championship"],
                condition=Q(championship__isnull=False),
                name="kartpedia_rule_series_season_unique",
            ),
            models.UniqueConstraint(
                fields=["page", "season"],
                condition=Q(championship__isnull=True),
                name="kartpedia_rule_general_season_unique",
            ),
            models.UniqueConstraint(
                fields=["page", "championship"],
                condition=Q(championship__isnull=False, is_current=True),
                name="kartpedia_rule_current_series_unique",
            ),
            models.UniqueConstraint(
                fields=["page"],
                condition=Q(championship__isnull=True, is_current=True),
                name="kartpedia_rule_current_general_unique",
            ),
        ]


class RaceClassTransition(Orderable):
    page = ParentalKey(
        KartpediaClassPage,
        on_delete=models.CASCADE,
        related_name="class_transitions",
    )
    to_class = models.ForeignKey(
        "website.RaceClass",
        on_delete=models.CASCADE,
        related_name="kartpedia_incoming_transitions",
        verbose_name="Следующий класс",
    )
    note = models.CharField(
        "Пояснение",
        max_length=500,
        help_text="Например: «Обычный вариант перехода; возраст и допуск зависят от регламента серии».",
    )

    panels = [
        FieldPanel("to_class"),
        FieldPanel("note"),
    ]

    def clean(self):
        super().clean()
        if self.page_id and self.to_class_id == self.page.race_class_id:
            raise ValidationError({"to_class": "Следующий класс должен отличаться от текущего."})

    def __str__(self):
        return f"{self.page.race_class.name} → {self.to_class.name}"

    class Meta(Orderable.Meta):
        verbose_name = "Рекомендуемый переход"
        verbose_name_plural = "Рекомендуемые переходы"
        constraints = [
            models.UniqueConstraint(
                fields=["page", "to_class"],
                name="kartpedia_transition_unique",
            ),
        ]
