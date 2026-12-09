from app.convert import ConvertSkill, convert

S = ConvertSkill()


async def test_length_km_to_miles():
    assert convert("حول 10 كم لميل") == "10 كيلومتر = 6.21 ميل."
    out = await S.try_handle(1, "حوّل 10 كم لميل")
    assert "6.21 ميل" in out


async def test_weight_kilo_resolves_by_target():
    out = convert("حول 20 كيلو بالرطل")
    assert out == "20 كيلوغرام = 44.09 رطل."


async def test_temperature():
    assert "89.6 فهرنهايت" in convert("حول 32 سلسيوس لفهرنهايت")
    assert "0 درجة مئوية" in convert("قديش 32 فهرنهايت كم درجة")


async def test_meters_and_feet():
    assert "3.28 قدم" in convert("حول 1 متر لقدم")
    assert "91.44 سنتيمتر" in convert("حول 3 قدم لسم")


async def test_non_convert_passes_through():
    assert await S.try_handle(1, "حولت المصاري على البيت") is None
    assert await S.try_handle(1, "شو الطقس اليوم") is None
    assert await S.try_handle(1, "حول 10 كم") is None  # no target unit
    assert await S.try_handle(1, "حول 10 كم لرطل") is None  # dimension mismatch
