from typing import Any

from django import forms
from django.core.files.uploadedfile import UploadedFile
from django.forms import BaseInlineFormSet, inlineformset_factory

from workshop_manager.applications.models import Application
from workshop_manager.communications.models import EmailTemplate
from workshop_manager.communications.rendering import unknown_placeholders
from workshop_manager.core import images
from workshop_manager.core.forms import BootstrapFormMixin, DateInput, DateTimeInput, TimeInput
from workshop_manager.core.models import SiteSettings
from workshop_manager.forms_builder.models import (
    CHOICE_KINDS,
    FormTemplate,
    Question,
    TemplateQuestion,
)
from workshop_manager.workshops.models import Level, Location, Session, Workshop, WorkshopType


class WorkshopCreateForm(BootstrapFormMixin, forms.Form):
    """Step one of a new workshop: what kind, what title, which questions to start with."""

    type = forms.ModelChoiceField(
        label="Rodzaj warsztatów",
        queryset=WorkshopType.objects.filter(is_active=True),
        empty_label=None,
    )
    title = forms.CharField(label="Tytuł", max_length=200)
    template = forms.ModelChoiceField(
        label="Pytania w formularzu zgłoszeniowym",
        queryset=FormTemplate.objects.all(),
        required=False,
        empty_label="Domyślne dla wybranego rodzaju",
        help_text="Pytania można potem dowolnie zmieniać.",
    )
    location = forms.ModelChoiceField(
        label="Miejsce",
        queryset=Location.objects.filter(is_active=True),
        required=False,
        empty_label="— wybiorę później —",
    )

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        locations = self.fields["location"].queryset  # type: ignore[attr-defined]
        if locations.count() == 1:
            self.fields["location"].initial = locations.first()

    def chosen_template(self) -> FormTemplate | None:
        template = self.cleaned_data.get("template")
        return template or self.cleaned_data["type"].default_form_template


class WorkshopForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = Workshop
        fields = [
            "type",
            "title",
            "subtitle",
            "description",
            "leader",
            "show_leader",
            "location",
            "show_location",
            "cover_image",
            "show_cover_image",
            "program",
            "show_program",
            "what_to_bring",
            "show_what_to_bring",
            "accommodation",
            "show_accommodation",
            "notes",
            "show_notes",
            "publish_at",
            "registration_opens_at",
            "registration_closes_at",
            "registration_closed",
            "show_capacity_notice",
            "is_cancelled",
            "cancellation_note",
        ]
        widgets = {
            "description": forms.Textarea(attrs={"rows": 6}),
            "program": forms.Textarea(attrs={"rows": 5}),
            "what_to_bring": forms.Textarea(attrs={"rows": 4}),
            "accommodation": forms.Textarea(attrs={"rows": 4}),
            "notes": forms.Textarea(attrs={"rows": 4}),
            "publish_at": DateTimeInput(),
            "registration_opens_at": DateTimeInput(),
            "registration_closes_at": DateTimeInput(),
            "cover_image": forms.ClearableFileInput(attrs={"accept": "image/*"}),
        }

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["location"].queryset = Location.objects.filter(is_active=True)  # type: ignore[attr-defined]
        self.fields["type"].queryset = WorkshopType.objects.filter(is_active=True)  # type: ignore[attr-defined]
        self.fields["type"].empty_label = None  # type: ignore[attr-defined]
        self.fields["location"].empty_label = "— bez miejsca —"  # type: ignore[attr-defined]

    def clean_cover_image(self) -> Any:
        """A new photo is stored at one sensible size, whatever was uploaded (core.images)."""
        photo = self.cleaned_data.get("cover_image")
        if isinstance(photo, UploadedFile):
            return images.shrink(photo)
        return photo

    def clean(self) -> dict[str, Any]:
        data = super().clean() or {}
        opens, closes = data.get("registration_opens_at"), data.get("registration_closes_at")
        if opens and closes and closes <= opens:
            self.add_error("registration_closes_at", "Koniec zapisów musi być po ich otwarciu.")
        if data.get("is_cancelled") and not data.get("cancellation_note"):
            self.add_error("cancellation_note", "Napisz krótko, dlaczego warsztat jest odwołany.")
        return data


class SessionForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = Session
        fields = ["date", "end_date", "start_time", "end_time", "note"]
        widgets = {
            "date": DateInput(),
            "end_date": DateInput(),
            "start_time": TimeInput(),
            "end_time": TimeInput(),
        }
        # The section's hint explains "Do dnia" once; a note under every row misaligns them.
        help_texts = {"end_date": ""}

    def clean(self) -> dict[str, Any]:
        data = super().clean() or {}
        start, end = data.get("start_time"), data.get("end_time")
        if start and end and end <= start:
            self.add_error("end_time", "Koniec spotkania musi być po jego rozpoczęciu.")
        first, last = data.get("date"), data.get("end_date")
        if first and last:
            if last < first:
                self.add_error("end_date", "Ostatni dzień nie może być przed pierwszym.")
            elif last == first:
                # The same day twice is just a one-day session.
                data["end_date"] = None
        return data


class LevelForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = Level
        fields = ["name", "description", "capacity", "price", "price_note"]


SessionFormSet = inlineformset_factory(
    Workshop,
    Session,
    form=SessionForm,
    extra=0,
    min_num=1,
    validate_min=True,
    can_delete=True,
)


class BaseLevelFormSet(BaseInlineFormSet):
    def clean(self) -> None:
        super().clean()
        for form in self.deleted_forms:
            level = form.instance
            if level.pk and level.applications.exists():
                raise forms.ValidationError(
                    f"Poziomu „{level.name}” nie można usunąć — są na niego zgłoszenia."
                )


LevelFormSet = inlineformset_factory(
    Workshop,
    Level,
    form=LevelForm,
    formset=BaseLevelFormSet,
    extra=0,
    min_num=1,
    validate_min=True,
    can_delete=True,
)


class StandardFieldsForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = Workshop
        fields = ["phone_mode", "adult_confirmation_mode", "remarks_mode"]


class ChoicesCleanMixin:
    """Choice questions need at least two answers; other kinds drop leftover choices."""

    def clean(self) -> dict[str, Any]:
        data = super().clean() or {}  # type: ignore[misc]
        kind, choices = data.get("kind"), data.get("choices", "")
        lines = [line for line in choices.splitlines() if line.strip()]
        if kind in CHOICE_KINDS and len(lines) < 2:
            self.add_error(  # type: ignore[attr-defined]
                "choices", "Podaj co najmniej dwie odpowiedzi, każdą w osobnym wierszu."
            )
        if kind not in CHOICE_KINDS:
            data["choices"] = ""
        return data


class QuestionForm(ChoicesCleanMixin, BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = Question
        fields = ["label", "help_text", "kind", "choices", "required", "level", "is_active"]
        widgets = {"choices": forms.Textarea(attrs={"rows": 4})}

    def __init__(self, *args: Any, workshop: Workshop, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["level"].queryset = workshop.levels.all()  # type: ignore[attr-defined]
        self.fields["level"].empty_label = "Wszystkie poziomy"  # type: ignore[attr-defined]


class AddTemplateForm(BootstrapFormMixin, forms.Form):
    template = forms.ModelChoiceField(
        label="Dodaj pytania z szablonu", queryset=FormTemplate.objects.all()
    )


class DuplicateForm(BootstrapFormMixin, forms.Form):
    title = forms.CharField(label="Tytuł nowego warsztatu", max_length=200)
    first_date = forms.DateField(
        label="Data pierwszego spotkania",
        required=False,
        widget=DateInput(),
        help_text="Pozostałe spotkania przesuną się o tyle samo dni. Puste = daty bez zmian.",
    )


class LocationForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = Location
        fields = ["name", "address", "map_url", "directions", "is_active"]
        widgets = {"directions": forms.Textarea(attrs={"rows": 4})}


# --- Settings (PRD §7.8, §7.5) ------------------------------------------------------------------

#: Maximum size of an uploaded logo.
LOGO_MAX_BYTES = 2 * 1024 * 1024


class SiteSettingsForm(BootstrapFormMixin, forms.ModelForm):
    """All settings on one page, drawn in sections (`SECTIONS`).

    The SMTP password is write-only: an empty field keeps the stored one, and the stored value
    is never sent back to the browser.
    """

    smtp_password = forms.CharField(
        label="hasło",
        required=False,
        strip=False,
        widget=forms.PasswordInput(render_value=False, attrs={"autocomplete": "new-password"}),
    )
    smtp_password_clear = forms.BooleanField(label="usuń zapisane hasło", required=False)

    SECTIONS = [
        (
            "Organizator",
            "Dane pokazywane na stronie i w stopce e-maili.",
            ["org_name", "org_short_name", "org_address", "contact_email", "contact_phone", "logo"],
        ),
        (
            "Logo i nazwa w pasku menu",
            "Co widać w lewym górnym rogu każdej strony i dokąd prowadzi kliknięcie.",
            ["brand_title", "brand_subtitle", "brand_url"],
        ),
        (
            "Konto bankowe",
            "Do wpisania w e-mailach polem {konto_bankowe}.",
            ["bank_account_holder", "bank_account_number"],
        ),
        (
            "Zgody w formularzu",
            "Zmiana treści zgody tworzy jej nową wersję; zgłoszenia wysłane wcześniej zachowują "
            "wersję, na którą osoba się zgodziła.",
            ["privacy_policy_url", "privacy_text", "marketing_enabled", "marketing_text"],
        ),
        (
            "Poczta wychodząca",
            "Serwer, przez który system wysyła e-maile. Po zapisaniu wyślij wiadomość testową.",
            [
                "smtp_enabled",
                "smtp_host",
                "smtp_port",
                "smtp_security",
                "smtp_username",
                "smtp_password",
                "smtp_password_clear",
                "from_name",
                "from_email",
                "reply_to",
            ],
        ),
        (
            "Powiadomienia o zgłoszeniach",
            "",
            ["admin_notifications", "admin_notification_email"],
        ),
    ]

    class Meta:
        model = SiteSettings
        fields = [
            "org_name",
            "org_short_name",
            "org_address",
            "contact_email",
            "contact_phone",
            "logo",
            "brand_title",
            "brand_subtitle",
            "brand_url",
            "bank_account_holder",
            "bank_account_number",
            "privacy_policy_url",
            "privacy_text",
            "marketing_enabled",
            "marketing_text",
            "smtp_enabled",
            "smtp_host",
            "smtp_port",
            "smtp_security",
            "smtp_username",
            "from_name",
            "from_email",
            "reply_to",
            "admin_notifications",
            "admin_notification_email",
        ]
        widgets = {
            "privacy_text": forms.Textarea(attrs={"rows": 5}),
            "logo": forms.ClearableFileInput(attrs={"accept": "image/png,image/jpeg"}),
            "admin_notifications": forms.RadioSelect(),
            "smtp_security": forms.RadioSelect(),
        }

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        if self.instance.has_smtp_password:
            self.fields[
                "smtp_password"
            ].help_text = "Hasło jest zapisane (zaszyfrowane). Pozostaw puste, aby go nie zmieniać."
        else:
            self.fields["smtp_password"].help_text = "Hasła aplikacji, nie hasła do konta."
            del self.fields["smtp_password_clear"]

    def sections(self) -> list[tuple[str, str, list[forms.BoundField]]]:
        return [
            (title, intro, [self[name] for name in names if name in self.fields])
            for title, intro, names in self.SECTIONS
        ]

    def clean_logo(self) -> Any:
        logo = self.cleaned_data.get("logo")
        if logo and getattr(logo, "size", 0) > LOGO_MAX_BYTES:
            raise forms.ValidationError("Plik jest za duży (najwyżej 2 MB).")
        return logo

    def clean(self) -> dict[str, Any]:
        data = super().clean() or {}
        if data.get("smtp_enabled"):
            if not data.get("smtp_host"):
                self.add_error("smtp_host", "Podaj adres serwera SMTP albo wyłącz własny serwer.")
            if not (data.get("from_email") or data.get("smtp_username")):
                self.add_error("from_email", "Podaj adres nadawcy.")
        return data

    def save(self, commit: bool = True) -> Any:
        site = super().save(commit=False)
        if self.cleaned_data.get("smtp_password_clear"):
            site.set_smtp_password("")
        elif self.cleaned_data.get("smtp_password"):
            site.set_smtp_password(self.cleaned_data["smtp_password"])
        if commit:
            site.save()
        return site


class TestEmailForm(BootstrapFormMixin, forms.Form):
    to_email = forms.EmailField(label="Wyślij wiadomość testową na adres")


class EmailTemplateForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = EmailTemplate
        fields = ["subject", "body"]
        widgets = {"body": forms.Textarea(attrs={"rows": 16})}

    def __init__(self, *args: Any, placeholders: dict[str, str], **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.placeholders = placeholders

    def clean(self) -> dict[str, Any]:
        data = super().clean() or {}
        for name in ("subject", "body"):
            unknown = unknown_placeholders(data.get(name, ""), self.placeholders)
            if unknown:
                listed = ", ".join("{" + u + "}" for u in unknown)
                self.add_error(name, f"Nieznane pola: {listed}. Sprawdź pisownię z listą obok.")
        return data


# --- Dictionaries (PRD §7.8) --------------------------------------------------------------------


class WorkshopTypeForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = WorkshopType
        fields = ["name", "default_levels", "default_form_template", "order", "is_active"]
        widgets = {"default_levels": forms.Textarea(attrs={"rows": 3})}
        help_texts = {
            "order": "Rodzaje z mniejszą liczbą są wyżej na listach.",
            "is_active": "Nieaktywnego rodzaju nie da się wybrać w nowych warsztatach.",
        }

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.fields["default_form_template"].empty_label = "— bez pytań —"  # type: ignore[attr-defined]


class FormTemplateForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = FormTemplate
        fields = ["name", "description"]


class TemplateQuestionForm(ChoicesCleanMixin, BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = TemplateQuestion
        fields = ["label", "help_text", "kind", "choices", "required", "level_name"]
        widgets = {"choices": forms.Textarea(attrs={"rows": 4})}


# --- Applications (PRD §7.3) ---------------------------------------------------------------------


class DecisionForm(BootstrapFormMixin, forms.Form):
    """The decision window: the e-mail as it will be sent, editable, and whether to send it."""

    notify = forms.BooleanField(label="Wyślij powiadomienie e-mailem", required=False, initial=True)
    subject = forms.CharField(label="Temat", max_length=200, required=False)
    body = forms.CharField(
        label="Treść",
        required=False,
        widget=forms.Textarea(attrs={"rows": 16}),
        help_text="Możesz dopisać osobiste zdanie albo zmienić treść — zmiany dotyczą tylko "
        "tego jednego e-maila.",
    )
    comment = forms.CharField(
        label="Komentarz do historii (widzi go tylko organizator)",
        required=False,
        max_length=500,
    )

    def __init__(self, *args: Any, with_email: bool = True, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        if not with_email:
            for name in ("notify", "subject", "body"):
                del self.fields[name]

    def clean(self) -> dict[str, Any]:
        data = super().clean() or {}
        if data.get("notify"):
            for name in ("subject", "body"):
                if not (data.get(name) or "").strip():
                    self.add_error(name, "Wpisz treść e-maila albo odznacz wysyłkę powiadomienia.")
        return data


class LevelChangeForm(BootstrapFormMixin, forms.Form):
    level = forms.ModelChoiceField(label="Poziom", queryset=Level.objects.none(), empty_label=None)

    def __init__(self, *args: Any, workshop: Workshop, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        field: forms.ModelChoiceField = self.fields["level"]  # type: ignore[assignment]
        field.queryset = workshop.levels.all()


class ApplicationEditForm(BootstrapFormMixin, forms.ModelForm):
    """Correcting the contact details of one application (the address identifies the person)."""

    class Meta:
        model = Application
        fields = ["first_name", "last_name", "phone", "remarks"]
        widgets = {"remarks": forms.Textarea(attrs={"rows": 3})}


class NotesForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = Application
        fields = ["admin_notes"]
        widgets = {"admin_notes": forms.Textarea(attrs={"rows": 4})}
        help_texts = {"admin_notes": "Widoczne tylko dla organizatorów."}
