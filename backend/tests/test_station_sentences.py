import pytest

from stations.sentences import Kind, Sentence, free_text, summary

# The free-seat sentence: free = count - round(rate * count), a half rounding the occupied count
# up. With 2-3 chargers and the free count's fraction within 0.25-0.75 the sentence gives a range.
# With one charger the rate is put in words in five bands (web-design.md section 7, design.md
# section 9 "패턴에 더한 것"). Every expected text below is worked out from that rule by hand.

# --- free_text: four chargers or more ---


def test_nine_chargers_at_0_4167_have_five_of_nine_free() -> None:
    # GIVEN 9 chargers at 0.4167: 3.75 occupied rounds to 4, so 5 are free
    # WHEN the sentence is made
    text = free_text(0.4167, 9)

    # THEN it says 5 of 9
    assert text == "보통 9대 중 5대가 비어 있어요"


def test_no_free_charger_says_there_is_no_free_seat() -> None:
    # GIVEN 8 chargers at 0.95: 7.6 occupied rounds to 8, so none is free
    # WHEN the sentence is made
    text = free_text(0.95, 8)

    # THEN it says there is no free seat
    assert text == "보통 빈 자리가 없어요"


def test_every_charger_free_says_all_of_them_are_free() -> None:
    # GIVEN 8 chargers at 0.04: 0.32 occupied rounds to 0, so all 8 are free
    # WHEN the sentence is made
    text = free_text(0.04, 8)

    # THEN it says all 8 are free
    assert text == "보통 8대가 모두 비어 있어요"


def test_exactly_half_an_occupied_charger_rounds_the_occupied_count_up() -> None:
    # GIVEN 4 chargers at 0.125: 0.5 occupied rounds up to 1, so 3 are free
    # WHEN the sentence is made
    text = free_text(0.125, 4)

    # THEN it says 3 of 4, not 4 of 4 and not a range (4 chargers are not "few")
    assert text == "보통 4대 중 3대가 비어 있어요"


# --- free_text: two or three chargers ---


@pytest.mark.parametrize(
    ("rate", "count", "expected"),
    [
        (0.25, 2, "보통 2대 중 1~2대가 비어 있어요"),
        (0.5, 3, "보통 3대 중 1~2대가 비어 있어요"),
    ],
    ids=["2-at-0.25", "3-at-0.5"],
)
def test_free_count_with_a_fraction_in_the_middle_is_said_as_a_range(
    rate: float, count: int, expected: str
) -> None:
    # GIVEN 2 or 3 chargers whose free count is 1.5 (fraction 0.5)
    # WHEN the sentence is made
    text = free_text(rate, count)

    # THEN it gives the range between the two whole counts
    assert text == expected


def test_range_from_zero_to_one_says_one_is_free_or_all_are_taken() -> None:
    # GIVEN 2 chargers at 0.75: 0.5 free, the range 0~1
    # WHEN the sentence is made
    text = free_text(0.75, 2)

    # THEN it says one is free or all are taken
    assert text == "보통 2대 중 1대가 비거나 다 차 있어요"


@pytest.mark.parametrize(
    "rate",
    [0.875, 0.625],
    ids=["fraction-0.25", "fraction-0.75"],
)
def test_fractions_0_25_and_0_75_are_inside_the_range(rate: float) -> None:
    # GIVEN 2 chargers whose free count is exactly 0.25 or 0.75
    # WHEN the sentence is made
    text = free_text(rate, 2)

    # THEN both bounds count as the middle: the 0~1 range is said
    assert text == "보통 2대 중 1대가 비거나 다 차 있어요"


def test_fraction_just_below_0_25_is_outside_the_range() -> None:
    # GIVEN 2 chargers at 0.9: 0.2 free, 1.8 occupied rounds to 2
    # WHEN the sentence is made
    text = free_text(0.9, 2)

    # THEN it is said as four chargers or more would be: no free seat
    assert text == "보통 빈 자리가 없어요"


@pytest.mark.parametrize(
    ("rate", "expected"),
    [
        (0.5, "보통 2대 중 1대가 비어 있어요"),
        (0.1, "보통 2대가 모두 비어 있어요"),
    ],
    ids=["whole-1", "fraction-0.8"],
)
def test_few_chargers_outside_the_range_are_said_like_many(rate: float, expected: str) -> None:
    # GIVEN 2 chargers whose free count is 1.0 (at 0.5) or 1.8 (at 0.1, 0.2 occupied rounds to 0)
    # WHEN the sentence is made
    text = free_text(rate, 2)

    # THEN it gives a single count
    assert text == expected


# --- free_text: one charger ---


@pytest.mark.parametrize(
    ("rate", "expected"),
    [
        (0.0, "거의 늘 비어 있어요"),
        (0.1249, "거의 늘 비어 있어요"),
        (0.125, "비어 있을 때가 더 많아요"),
        (0.3749, "비어 있을 때가 더 많아요"),
        (0.375, "절반쯤 비어 있어요"),
        (0.6249, "절반쯤 비어 있어요"),
        (0.625, "차 있을 때가 더 많아요"),
        (0.8749, "차 있을 때가 더 많아요"),
        (0.875, "거의 늘 차 있어요"),
        (1.0, "거의 늘 차 있어요"),
    ],
)
def test_single_charger_puts_the_rate_in_words_with_each_bound_in_the_upper_band(
    rate: float, expected: str
) -> None:
    # GIVEN one charger at the rate
    # WHEN the sentence is made
    text = free_text(rate, 1)

    # THEN the band's words are given, a bound belonging to the band above it
    assert text == expected


# --- free_text: nothing to say, out of range ---


def test_no_rate_gives_no_sentence() -> None:
    # GIVEN no rate (an insufficient cell)
    # WHEN the sentence is made
    text = free_text(None, 4)

    # THEN there is none
    assert text is None


def test_no_charger_gives_no_sentence() -> None:
    # GIVEN a rate but zero chargers
    # WHEN the sentence is made
    text = free_text(0.5, 0)

    # THEN there is none
    assert text is None


def test_rate_above_one_is_read_as_one() -> None:
    # GIVEN 4 chargers at 1.3
    # WHEN the sentence is made
    text = free_text(1.3, 4)

    # THEN it is said as a full station
    assert text == "보통 빈 자리가 없어요"


def test_rate_below_zero_is_read_as_zero() -> None:
    # GIVEN 4 chargers at -0.1
    # WHEN the sentence is made
    text = free_text(-0.1, 4)

    # THEN it is said as an empty station
    assert text == "보통 4대가 모두 비어 있어요"


# --- summary ---


def test_out_of_service_station_says_every_charger_is_broken() -> None:
    # GIVEN a station out of service with no rate
    # WHEN its summary is made
    sentence = summary(out_of_service=True, rate=None, charger_count=4)

    # THEN it is the out_of_service sentence
    assert sentence == Sentence(
        kind=Kind.OUT_OF_SERVICE, text="지금은 충전기가 모두 고장 상태예요", highlight=None
    )


def test_out_of_service_comes_before_a_rate() -> None:
    # GIVEN a station out of service that still has a rate for the slot
    # WHEN its summary is made
    sentence = summary(out_of_service=True, rate=0.0, charger_count=4)

    # THEN it is still the out_of_service sentence, not a free-seat one
    assert sentence == Sentence(
        kind=Kind.OUT_OF_SERVICE, text="지금은 충전기가 모두 고장 상태예요", highlight=None
    )


def test_no_rate_says_there_is_not_enough_record() -> None:
    # GIVEN a station in service without a rate for the slot
    # WHEN its summary is made
    sentence = summary(out_of_service=False, rate=None, charger_count=4)

    # THEN it is the no_data sentence
    assert sentence == Sentence(
        kind=Kind.NO_DATA, text="아직 기록이 충분하지 않아요", highlight=None
    )


def test_no_charger_of_the_kind_says_there_is_not_enough_record() -> None:
    # GIVEN a station in service with a rate but no charger to count
    # WHEN its summary is made
    sentence = summary(out_of_service=False, rate=0.5, charger_count=0)

    # THEN it is the no_data sentence, as there is no free-seat sentence to give
    assert sentence == Sentence(
        kind=Kind.NO_DATA, text="아직 기록이 충분하지 않아요", highlight=None
    )


def test_rate_in_service_gives_the_free_seat_sentence() -> None:
    # GIVEN a station in service with 9 chargers at 0.4167
    # WHEN its summary is made
    sentence = summary(out_of_service=False, rate=0.4167, charger_count=9)

    # THEN it is a free sentence with the free-seat text
    assert sentence == Sentence(
        kind=Kind.FREE, text="보통 9대 중 5대가 비어 있어요", highlight=None
    )


@pytest.mark.parametrize(
    ("out_of_service", "rate", "charger_count"),
    [(True, 0.5, 4), (False, None, 4), (False, 0.5, 4), (False, 0.5, 1)],
    ids=["out-of-service", "no-data", "free", "single-charger"],
)
def test_summary_never_has_a_highlight(
    out_of_service: bool, rate: float | None, charger_count: int
) -> None:
    # GIVEN any of the kinds of summary
    # WHEN it is made
    sentence = summary(out_of_service=out_of_service, rate=rate, charger_count=charger_count)

    # THEN nothing is to be underlined
    assert sentence.highlight is None


# --- Kind ---


def test_kind_values_are_the_contract_strings() -> None:
    # GIVEN the kinds of sentence this module makes
    # WHEN their values are read
    values = {kind.value for kind in Kind}

    # THEN they are exactly the strings the API has promised
    assert values == {"free", "no_data", "out_of_service"}
    assert (Kind.FREE, Kind.NO_DATA, Kind.OUT_OF_SERVICE) == ("free", "no_data", "out_of_service")
