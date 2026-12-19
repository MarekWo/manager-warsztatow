from datetime import date, datetime, time
from zoneinfo import ZoneInfo

import pytest
import time_machine
from django.urls import reverse

from tests.factories import AdminFactory, LevelFactory, SessionFactory, WorkshopFactory

WARSAW = ZoneInfo("Europe/Warsaw")
NOW = datetime(2026, 10, 25, 12, 0, tzinfo=WARSAW)


def published(**kwargs):
    workshop = WorkshopFactory(publish_at=datetime(2026, 10, 20, 9, tzinfo=WARSAW), **kwargs)
    SessionFactory(
        workshop=workshop, date=date(2026, 11, 28), start_time=time(10), end_time=time(16)
    )
    SessionFactory(
        workshop=workshop, date=date(2026, 12, 12), start_time=time(10), end_time=time(16)
    )
    LevelFactory(workshop=workshop, name="Początkujący", price=600, price_note="deska osobno")
    return workshop


@pytest.fixture(autouse=True)
def _clock():
    with time_machine.travel(NOW, tick=False):
        yield


@pytest.mark.django_db
def test_home_lists_published_workshops_only(client):
    published(title="Rekolekcje z ikoną")
    WorkshopFactory(title="Szkic mozaiki")
    content = client.get(reverse("public:home")).content.decode()
    assert "Rekolekcje z ikoną" in content
    assert "28.11–12.12.2026 · 2 spotkania" in content
    assert "Zapisy otwarte" in content
    assert "Szkic mozaiki" not in content
    assert "Obecnie nie są planowane" not in content


@pytest.mark.django_db
def test_home_lists_the_newest_announcement_first(client):
    older = WorkshopFactory(
        title="Ogłoszona wcześniej", publish_at=datetime(2026, 9, 1, tzinfo=WARSAW)
    )
    SessionFactory(workshop=older, date=date(2026, 11, 7))
    newer = WorkshopFactory(
        title="Ogłoszona później", publish_at=datetime(2026, 10, 1, tzinfo=WARSAW)
    )
    SessionFactory(workshop=newer, date=date(2027, 1, 30))
    content = client.get(reverse("public:home")).content.decode()
    assert content.index("Ogłoszona później") < content.index("Ogłoszona wcześniej")


@pytest.mark.django_db
def test_a_multi_day_session_is_one_line_with_its_days(client):
    workshop = WorkshopFactory(publish_at=datetime(2026, 10, 20, 9, tzinfo=WARSAW))
    SessionFactory(
        workshop=workshop,
        date=date(2027, 1, 30),
        end_date=date(2027, 1, 31),
        start_time=time(9),
        end_time=time(17),
    )
    SessionFactory(
        workshop=workshop,
        date=date(2027, 2, 27),
        end_date=date(2027, 3, 1),
        start_time=time(9),
        end_time=time(17),
    )
    assert "30.01–01.03.2027 · 2 spotkania" in client.get(reverse("public:home")).content.decode()
    content = client.get(workshop.get_absolute_url()).content.decode()
    assert "sobota–niedziela, 30–31 stycznia 2027" in content
    assert "sobota–poniedziałek, 27 lutego – 1 marca 2027" in content
    assert "09:00–17:00 każdego dnia" in content


@pytest.mark.django_db
def test_workshop_page_shows_dates_levels_and_sections(client):
    workshop = published(notes="Wpłaty po 1 stycznia.", program="Dzień 1: rysunek")
    content = client.get(workshop.get_absolute_url()).content.decode()
    assert "sobota, 28 listopada 2026" in content
    assert "10:00–16:00" in content
    assert "600 zł" in content
    assert "deska osobno" in content
    assert "Wpłaty po 1 stycznia." in content
    assert "Dzień 1: rysunek" not in content  # the programme section is off by default


@pytest.mark.django_db
def test_drafts_are_hidden_from_visitors_but_previewable_by_staff(client):
    draft = WorkshopFactory()
    assert client.get(draft.get_absolute_url()).status_code == 404
    client.force_login(AdminFactory())
    response = client.get(draft.get_absolute_url())
    assert response.status_code == 200
    assert "Podgląd." in response.content.decode()


@pytest.mark.django_db
def test_cancelled_workshop_says_so(client):
    workshop = published(is_cancelled=True, cancellation_note="Choroba prowadzącego.")
    content = client.get(workshop.get_absolute_url()).content.decode()
    assert "Warsztat został odwołany." in content
    assert "Choroba prowadzącego." in content


@pytest.mark.django_db
def test_description_is_escaped_and_links_are_clickable(client):
    workshop = published(description="<script>alert(1)</script>\n\nZobacz https://example.com")
    content = client.get(workshop.get_absolute_url()).content.decode()
    assert "<script>alert(1)</script>" not in content
    assert '<a href="https://example.com"' in content


def test_rich_text_makes_lists_paragraphs_and_phone_links():
    from workshop_manager.workshops.templatetags.workshop_tags import rich_text

    html = rich_text(
        "Uczestnicy będą mieli możliwość:\n- cięcia tesser,\n- <b>kompozycji</b>.\n\n"
        "Pierwszy akapit\nz łamaniem.\n\n"
        "Tel. 737 540 105 lub ikona@example.com; konto 12 3456 7890 1234 5678 9012 3456"
    )
    assert "<p>Uczestnicy będą mieli możliwość:</p>\n<ul><li>cięcia tesser,</li>" in html
    assert "<li>&lt;b&gt;kompozycji&lt;/b&gt;.</li></ul>" in html
    assert "<p>Pierwszy akapit<br>z łamaniem.</p>" in html
    assert '<a href="tel:+48737540105">737 540 105</a>' in html
    assert 'href="mailto:ikona@example.com"' in html
    assert "tel:" not in html.split("konto")[1]  # an account number is not a phone


@pytest.mark.django_db
def test_photo_opens_full_size_next_to_the_description(client):
    workshop = published(description="Opis", cover_image="workshops/ikona.jpg")
    content = client.get(workshop.get_absolute_url()).content.decode()
    assert '<div class="workshop-intro mb-4">' in content
    assert 'class="workshop-photo-link"' in content


@pytest.mark.django_db
def test_preview_tells_staff_when_registration_will_run(client):
    draft = WorkshopFactory()
    SessionFactory(workshop=draft, date=date(2026, 12, 5), start_time=time(9), end_time=time(17))
    client.force_login(AdminFactory())
    content = client.get(draft.get_absolute_url()).content.decode()
    assert "Zapisy ruszą\n" in content or "Zapisy ruszą" in content
    assert "z chwilą publikacji i potrwają do 5 grudnia 2026, 09:00." in content
