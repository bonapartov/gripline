"""Платная подписка: настройки, подписчики, платежи и журнал уведомлений."""

from decimal import Decimal

from django.conf import settings
from django.db import models
from django.utils import timezone
from wagtail.images.models import Image


class SubscriptionSettings(models.Model):
    """Настройки платного контента и подписки — редактируются в админке без
    правок кода (Wagtail Admin → Подписка → Настройки)."""

    enabled = models.BooleanField(
        "Подписка включена",
        default=True,
        help_text="Выключено — платные статьи открываются всем, кнопки оплаты скрыты.",
    )
    reader_registration_enabled = models.BooleanField(
        "Регистрация читателей включена",
        default=False,
        help_text=(
            "Выключено — на странице входа скрыта роль «Читатель», закрыта регистрация "
            "читателей и бесплатный блок у платных статей; существующие читатели могут входить."
        ),
    )
    price = models.DecimalField(
        "Цена подписки, ₽",
        max_digits=10,
        decimal_places=2,
        default=Decimal("4900.00"),
    )
    period_days = models.PositiveIntegerField(
        "Срок подписки, дней",
        default=365,
        help_text="На сколько дней открывается доступ после оплаты (по умолчанию год).",
    )
    reminder_days_before = models.PositiveSmallIntegerField(
        "Напоминать за N дней до окончания",
        default=7,
        help_text="За сколько дней до конца подписки отправить письмо о продлении.",
    )
    free_trial_enabled = models.BooleanField(
        "Бесплатный пробный доступ",
        default=True,
        help_text=(
            "Зарегистрированный читатель без подписки может бесплатно прочитать "
            "несколько платных статей за ограниченное время — один раз."
        ),
    )
    free_trial_articles = models.PositiveSmallIntegerField(
        "Сколько статей бесплатно",
        default=3,
        help_text="Сколько платных статей можно открыть в пробном доступе.",
    )
    free_trial_hours = models.PositiveSmallIntegerField(
        "Пробный доступ действует, часов",
        default=24,
        help_text="Отсчёт начинается с первого открытия платной статьи.",
    )
    icon = models.ForeignKey(
        Image,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        verbose_name="Иконка платной статьи",
        help_text="Небольшая картинка-метка, которая показывается у платных статей "
                  "(в шапке, в списках и у обрыва).",
    )
    subscription_page_url = models.CharField(
        "Ссылка на страницу «Подписка»",
        max_length=255,
        default="/subscription/",
        help_text="Куда ведут иконка платной статьи и кнопка у обрыва.",
    )
    page_title = models.CharField(
        "Заголовок страницы «Подписка»",
        max_length=255,
        default="Подписка Gripline",
    )
    page_intro = models.TextField(
        "Описание на странице «Подписка»",
        blank=True,
        default="Доступ ко всем платным статьям сайта на год.",
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Настройки подписки"
        verbose_name_plural = "Настройки подписки"

    def __str__(self):
        return "Настройки подписки"

    @classmethod
    def get(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj

    @property
    def period_label(self):
        if self.period_days == 365:
            return "год"
        if self.period_days == 30:
            return "месяц"
        return f"{self.period_days} дн."


class PaywallOfferSettings(models.Model):
    """Тексты блока предложения у обрыва платной статьи — отдельный пункт
    админки «Подписка → Тексты предложения», чтобы править без кода."""

    offer_heading = models.CharField(
        "Заголовок блока", max_length=255, default="Читайте дальше",
    )
    login_prompt = models.CharField(
        "Текст перед ссылкой входа", max_length=255, default="Уже есть аккаунт?",
    )
    login_label = models.CharField(
        "Текст ссылки входа", max_length=100, default="Войти",
    )
    free_title = models.CharField(
        "Заголовок бесплатного блока", max_length=100, default="Бесплатно",
    )
    free_offer_subtitle = models.CharField(
        "Подпись бесплатного блока", max_length=255,
        default="Просто зарегистрируйтесь",
    )
    free_button = models.CharField(
        "Кнопка регистрации", max_length=100, default="Войти или зарегистрироваться",
    )
    reader_auth_title = models.CharField(
        "Заголовок страницы входа/регистрации", max_length=255,
        default="Доступ к платным статьям",
    )
    login_tab_label = models.CharField(
        "Вкладка «Вход»", max_length=100, default="Вход",
    )
    register_tab_label = models.CharField(
        "Вкладка «Регистрация»", max_length=100, default="Регистрация",
    )
    register_submit_label = models.CharField(
        "Кнопка «Получить код»", max_length=100, default="Получить код",
    )
    login_submit_label = models.CharField(
        "Кнопка входа", max_length=100, default="Войти",
    )
    trial_bullets = models.TextField(
        "Условия пробного доступа на странице регистрации (по строке)",
        blank=True,
        default=(
            "Регистрация бесплатная, банковская карта не нужна\n"
            "Можно в любой момент начать пробный доступ: {hours} ч / до {articles} платных статей\n"
            "Пробный доступ закончится через {hours} ч или после открытия до {articles} статей и даётся только один раз"
        ),
        help_text=(
            "Подстановки: {hours}, {articles}. Каждая строка — отдельный пункт списка."
        ),
    )
    trial_activate_text = models.CharField(
        "Текст активации пробного доступа", max_length=255,
        default="Хочу активировать бесплатный пробный доступ: {hours} ч / до {articles} платных статей",
        help_text="Подстановки: {hours}, {articles}.",
    )
    trial_now_label = models.CharField(
        "Кнопка «Сейчас»", max_length=50, default="Сейчас",
    )
    trial_later_label = models.CharField(
        "Кнопка «Позже»", max_length=50, default="Позже",
    )
    newsletter_label = models.CharField(
        "Подпись согласия на рассылку", max_length=255,
        default="Хочу получать новости и специальные предложения Gripline по email",
    )
    free_offer_bullets = models.TextField(
        "Что входит — бесплатный блок (по строке)",
        blank=True,
        default=(
            "Доступ к 3 платным статьям за 24 часа (однократно)\n"
            "Ограниченный доступ к платным материалам"
        ),
        help_text="Каждая строка — отдельный пункт списка «Что входит».",
    )
    free_trial_active_text = models.CharField(
        "Текст активного пробного доступа", max_length=255,
        default="Пробный доступ активен: осталось {remaining} из {total} статей{until}.",
        help_text="Подстановки: {remaining}, {total}, {until}.",
    )
    free_trial_used_text = models.CharField(
        "Текст исчерпанного пробного доступа", max_length=255,
        default="Пробный доступ использован. Оформите подписку, чтобы читать все платные статьи.",
    )
    staff_note = models.CharField(
        "Пояснение для staff", max_length=255,
        default="Так статья выглядит для неподписанного читателя. Полный текст — в предпросмотре в админке.",
    )
    details_label = models.CharField(
        "Подпись «Что входит»", max_length=100, default="Что входит",
    )
    paid_badge = models.CharField(
        "Бейдж платного блока", max_length=100, default="Подписка",
    )
    paid_title = models.CharField(
        "Заголовок платного блока", max_length=100, default="Все платные статьи",
    )
    paid_button = models.CharField(
        "Кнопка оплаты", max_length=100, default="Оформить подписку",
    )
    paid_offer_bullets = models.TextField(
        "Что входит — подписка (по строке)",
        blank=True,
        default=(
            "Безлимитный доступ ко всем платным статьям\n"
            "Новые платные материалы по мере выхода\n"
            "Автопродление раз в год — можно отключить"
        ),
        help_text="Каждая строка — отдельный пункт списка «Что входит».",
    )
    more_link_label = models.CharField(
        "Ссылка «Подробнее о подписке»", max_length=100,
        default="Подробнее о подписке",
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Тексты предложения"
        verbose_name_plural = "Тексты предложения"

    def __str__(self):
        return "Тексты предложения"

    @classmethod
    def get(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj


class SubscriptionPromoSettings(models.Model):
    """Акция: старая цена (зачёркнутая) и скидка — сумма или процент.
    Что заполнено, то и показывается в блоке подписки."""

    old_price = models.DecimalField(
        "Старая цена (зачёркнутая), ₽",
        max_digits=10, decimal_places=2, null=True, blank=True,
        help_text="Необязательно: показывается зачёркнутой рядом с ценой.",
    )
    discount_amount = models.DecimalField(
        "Скидка, ₽", max_digits=10, decimal_places=2, null=True, blank=True,
        help_text="Показывается как «−N ₽». Заполните сумму или процент.",
    )
    discount_percent = models.PositiveSmallIntegerField(
        "Скидка, %", null=True, blank=True,
        help_text="Показывается как «−N%». Заполните сумму или процент.",
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Акция"
        verbose_name_plural = "Акция"

    def __str__(self):
        return "Акция"

    @classmethod
    def get(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj


class Subscription(models.Model):
    """Подписка пользователя. Одна запись на пользователя: продление/новый
    платёж обновляет paid_until, история платежей — в Payment."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="subscription",
        verbose_name="Пользователь",
    )
    started_at = models.DateTimeField("Начало подписки", default=timezone.now)
    paid_until = models.DateTimeField("Оплачено до")
    auto_renew = models.BooleanField("Автопродление", default=True)
    provider = models.CharField("Платёжный провайдер", max_length=32, blank=True)
    provider_subscription_id = models.CharField(
        "ID подписки у провайдера", max_length=128, blank=True
    )
    payment_method_id = models.CharField(
        "ID способа оплаты у провайдера", max_length=128, blank=True
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Подписка"
        verbose_name_plural = "Подписки"
        ordering = ("-paid_until",)

    def __str__(self):
        return f"Подписка {self.user.email} до {self.paid_until:%d.%m.%Y}"

    @property
    def is_active(self):
        return self.paid_until is not None and self.paid_until > timezone.now()

    @property
    def days_left(self):
        if not self.paid_until:
            return 0
        delta = self.paid_until - timezone.now()
        return max(delta.days, 0)

    @property
    def status_label(self):
        if self.is_active:
            return "Активна"
        return "Истекла"


class Payment(models.Model):
    """История платежей за подписку (в том числе рекуррентных)."""

    STATUS_CHOICES = [
        ("pending", "Ожидает оплаты"),
        ("succeeded", "Оплачен"),
        ("canceled", "Отменён"),
        ("refunded", "Возврат"),
    ]

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="subscription_payments",
        verbose_name="Пользователь",
    )
    subscription = models.ForeignKey(
        Subscription,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="payments",
        verbose_name="Подписка",
    )
    provider = models.CharField("Платёжный провайдер", max_length=32, blank=True)
    provider_payment_id = models.CharField(
        "ID платежа у провайдера", max_length=128, blank=True, db_index=True
    )
    amount = models.DecimalField("Сумма", max_digits=10, decimal_places=2)
    currency = models.CharField("Валюта", max_length=8, default="RUB")
    status = models.CharField(
        "Статус", max_length=16, choices=STATUS_CHOICES, default="pending"
    )
    description = models.CharField("Назначение", max_length=255, blank=True)
    paid_at = models.DateTimeField("Дата оплаты", null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Платёж за подписку"
        verbose_name_plural = "Платежи за подписку"
        ordering = ("-created_at",)

    def __str__(self):
        return f"{self.user.email}: {self.amount} {self.currency} ({self.get_status_display()})"


class SubscriptionNotification(models.Model):
    """Журнал отправленных уведомлений о подписке: напоминания о продлении,
    подтверждения оплаты, ошибки списания. Нужен для «информера» в админке —
    видно, что отправлено, когда и чем закончилось."""

    KIND_CHOICES = [
        ("reminder", "Напоминание о продлении"),
        ("payment_success", "Оплата прошла"),
        ("payment_failed", "Ошибка списания"),
        ("renewed", "Подписка продлена"),
        ("canceled", "Автопродление отключено"),
    ]
    CHANNEL_CHOICES = [
        ("email", "Email"),
        ("telegram", "Telegram"),
    ]
    STATUS_CHOICES = [
        ("sent", "Отправлено"),
        ("error", "Ошибка"),
    ]

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="subscription_notifications",
        verbose_name="Пользователь",
    )
    subscription = models.ForeignKey(
        Subscription,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="notifications",
        verbose_name="Подписка",
    )
    kind = models.CharField("Тип уведомления", max_length=20, choices=KIND_CHOICES)
    channel = models.CharField(
        "Канал", max_length=12, choices=CHANNEL_CHOICES, default="email"
    )
    status = models.CharField(
        "Статус отправки", max_length=10, choices=STATUS_CHOICES, default="sent"
    )
    error = models.TextField("Текст ошибки", blank=True)
    created_at = models.DateTimeField("Дата отправки", auto_now_add=True, db_index=True)

    class Meta:
        verbose_name = "Уведомление подписчику"
        verbose_name_plural = "Уведомления подписчикам"
        ordering = ("-created_at",)

    def __str__(self):
        return f"{self.get_kind_display()} — {self.user} ({self.get_status_display()})"


class FreeArticleRead(models.Model):
    """Учёт бесплатных прочтений платных статей зарегистрированным
    пользователем (пробный доступ: N статей за 24 часа, однократно).

    Окно пробного доступа начинается с первого прочтения; повторное открытие
    той же статьи квоту не тратит. После окончания окна доступ закрывается
    навсегда — повторно пробный период не выдаётся.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="free_article_reads",
        verbose_name="Пользователь",
    )
    article = models.ForeignKey(
        "website.ArticlePage",
        on_delete=models.CASCADE,
        related_name="free_reads",
        verbose_name="Статья",
    )
    created_at = models.DateTimeField("Дата прочтения", auto_now_add=True, db_index=True)

    class Meta:
        verbose_name = "Бесплатное прочтение платной статьи"
        verbose_name_plural = "Бесплатные прочтения платных статей"
        ordering = ("-created_at",)
        constraints = [
            models.UniqueConstraint(
                fields=["user", "article"],
                name="unique_free_read_user_article",
            )
        ]

    def __str__(self):
        return f"{self.user.email} — {self.article_id}"
