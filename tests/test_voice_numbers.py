from app.voice import spoken_clean, spoken_numbers


def test_currency_percent_and_thousands():
    assert spoken_numbers("السعر $5 و€1,200") == "السعر 5 دولار و1200 يورو"
    assert spoken_numbers("زاد 12.5%") == "زاد 12.5 بالمية"
    assert spoken_numbers("عندي 1,500,000 ليرة") == "عندي 1500000 ليرة"


def test_units_and_times_and_ranges():
    assert spoken_numbers("مشيت 5km و2kg") == "مشيت 5 كيلومتر و2 كيلو"
    assert spoken_numbers("الاجتماع 3:30") == "الاجتماع 3 و30 دقيقة"
    assert spoken_numbers("الساعة 14:00") == "الساعة 14"
    assert spoken_numbers("من 10-20 يوم") == "من 10 إلى 20 يوم"


def test_english_names_and_plain_numbers_untouched():
    t = "افتح GitHub وجرب Python 3.12 مع iPhone 15"
    assert spoken_numbers(t) == t
    assert spoken_numbers("رقمي 0551423893") == "رقمي 0551423893"


def test_dates_do_not_become_ranges():
    assert "إلى" not in spoken_numbers("تاريخ 2026-12-09")


def test_spoken_clean_applies_it_before_markdown_strip():
    assert spoken_clean("**السعر** $5 بس") == "السعر 5 دولار بس"
