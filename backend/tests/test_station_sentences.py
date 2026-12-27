from collections.abc import Iterable

import pytest

from stations.sentences import (
    Conclusion,
    Kind,
    Profile,
    Profiles,
    Sentence,
    conclusion,
    day_sentence,
    free_text,
    summary,
)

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


# --- conclusion sentence: building profiles ---

# The conclusion sentence (web-design.md section 7 "결론 문장"). A profile is 24 hourly values.
# Drop the two highest and two lowest known values to get "high" and "low". Busy hours are the
# longest run at or above low + 0.6 * (high - low), quiet hours the longest run at or below
# low + 0.4 * (high - low). Runs wrap past midnight. Busy hours averaging 60% or more are "붐벼요",
# from 30% to below 60% "이용이 많아요". Every expected text is worked out by hand.

LOW = 0.2
HIGH = 0.7
NO_DATA = Sentence(kind=Kind.NO_DATA, text="아직 기록이 충분하지 않아요", highlight=None)
OUT_OF_SERVICE = Sentence(
    kind=Kind.OUT_OF_SERVICE, text="지금은 충전기가 모두 고장 상태예요", highlight=None
)
MOSTLY_FREE = Sentence(kind=Kind.MOSTLY_FREE, text="거의 늘 여유 있어요", highlight=None)
MOSTLY_FULL = Sentence(kind=Kind.MOSTLY_FULL, text="거의 늘 차 있어요", highlight=None)


def _hours(start: int, length: int) -> list[int]:
    """`length` hours from `start`, wrapping past midnight."""
    return [(start + offset) % 24 for offset in range(length)]


def _high_at(hours: Iterable[int], *, high: float = HIGH, low: float = LOW) -> list[float | None]:
    """A profile at `high` in the given hours and at `low` in the others."""
    chosen = set(hours)
    return [high if hour in chosen else low for hour in range(24)]


def _busy(span: str) -> Sentence:
    return Sentence(kind=Kind.BUSY, text=f"{span} 붐벼요", highlight=span)


def _often_used(span: str) -> Sentence:
    """The busy sentence when the busy hours average below 60%."""
    return Sentence(kind=Kind.BUSY, text=f"{span} 이용이 많아요", highlight=span)


def _quiet(span: str) -> Sentence:
    return Sentence(kind=Kind.QUIET, text=f"{span} 한가해요", highlight=span)


def _all_day(word: str) -> Sentence:
    return Sentence(kind=Kind.ALL_DAY, text=f"하루 종일 {word}", highlight=None)


# Busy from 22h for 10 hours: high = 0.7, low = 0.2, busy from 0.5
BUSY_22_TO_8 = _high_at(_hours(22, 10))
# High for 14 hours from 21h (too long to be busy), so quiet from 11h for 10 hours (up to 0.4)
QUIET_11_TO_21 = _high_at(_hours(21, 14))
# Every value below 0.3
ALL_FREE = [0.1] * 24

# Flat (0.1 apart) at a mean of 0.35 and of 0.45, the two middle bands of an all-day sentence
RATHER_FREE = [0.3] * 12 + [0.4] * 12
HALF_USED = [0.4] * 12 + [0.5] * 12


# --- conclusion sentence: how many hours are known ---


def test_profile_with_11_known_hours_is_no_data() -> None:
    # GIVEN 11 hours at 0.1 and 13 hours without a value
    profile: Profile = [0.1] * 11 + [None] * 13

    # WHEN its sentence is made
    sentence = day_sentence(profile)

    # THEN there is not enough record
    assert sentence == NO_DATA


def test_profile_with_12_known_hours_has_a_sentence() -> None:
    # GIVEN 12 hours at 0.1 and 12 hours without a value
    profile: Profile = [0.1] * 12 + [None] * 12

    # WHEN its sentence is made
    sentence = day_sentence(profile)

    # THEN it is said: mostly free
    assert sentence == MOSTLY_FREE


# --- conclusion sentence: mostly free, mostly full, spikes ---


def test_high_value_below_30_percent_after_dropping_the_top_two_is_mostly_free() -> None:
    # GIVEN 22 hours at 0.29 and two hours at 0.9 and 0.95: the high value is 0.29
    profile = [0.29] * 22 + [0.9, 0.95]

    # WHEN its sentence is made
    sentence = day_sentence(profile)

    # THEN it is mostly free
    assert sentence == MOSTLY_FREE


def test_low_value_of_60_percent_after_dropping_the_bottom_two_is_mostly_full() -> None:
    # GIVEN two hours at 0.0 and 0.1 and 22 hours at 0.6: the low value is 0.6
    profile = [0.0, 0.1] + [0.6] * 22

    # WHEN its sentence is made
    sentence = day_sentence(profile)

    # THEN it is mostly full
    assert sentence == MOSTLY_FULL


def test_one_hour_spike_is_dropped_and_the_day_is_flat() -> None:
    # GIVEN 23 hours at 0.3 and one hour at 0.9: high and low are both 0.3
    profile = [0.3] * 23 + [0.9]

    # WHEN its sentence is made
    sentence = day_sentence(profile)

    # THEN it is all day, said by the mean (23 * 0.3 + 0.9) / 24 = 0.325
    assert sentence == _all_day("여유 있는 편이에요")


# --- conclusion sentence: flat day ---


@pytest.mark.parametrize(
    ("low", "high", "word"),
    [
        (0.2, 0.32, "여유 있어요"),
        (0.3, 0.4, "여유 있는 편이에요"),
        (0.4, 0.5, "절반쯤 사용 중이에요"),
        (0.55, 0.68, "붐벼요"),
    ],
    ids=["mean-0.26", "mean-0.35", "mean-0.45", "mean-0.615"],
)
def test_spread_below_15_points_is_all_day_with_the_word_of_the_mean(
    low: float, high: float, word: str
) -> None:
    # GIVEN 12 hours at the low value and 12 at the high value, less than 0.15 apart
    profile = [low] * 12 + [high] * 12

    # WHEN its sentence is made
    sentence = day_sentence(profile)

    # THEN it is all day, the word chosen by the mean (below 0.3, below 0.375, below 0.6, from 0.6)
    assert sentence == _all_day(word)


@pytest.mark.parametrize(
    ("low", "high", "word"),
    [
        (0.25, 0.35, "여유 있는 편이에요"),
        (0.315, 0.435, "절반쯤 사용 중이에요"),
        (0.55, 0.65, "붐벼요"),
    ],
    ids=["mean-0.3", "mean-0.375", "mean-0.6"],
)
def test_all_day_mean_exactly_on_a_bound_takes_the_word_above_it(
    low: float, high: float, word: str
) -> None:
    # GIVEN hours alternating between two close values, averaging exactly 0.3, 0.375 or 0.6
    # (added up in floating point the mean can fall just below the bound)
    profile = [low if hour % 2 == 0 else high for hour in range(24)]

    # WHEN its sentence is made
    sentence = day_sentence(profile)

    # THEN it is all day, the bound belonging to the word above it
    assert sentence == _all_day(word)


@pytest.mark.parametrize(
    ("low", "high", "word"),
    [
        (0.2499, 0.3499, "여유 있어요"),
        (0.3249, 0.4249, "여유 있는 편이에요"),
        (0.5499, 0.6499, "절반쯤 사용 중이에요"),
    ],
    ids=["mean-0.2999", "mean-0.3749", "mean-0.5999"],
)
def test_all_day_mean_just_below_a_bound_takes_the_word_below_it(
    low: float, high: float, word: str
) -> None:
    # GIVEN hours alternating between two values 0.1 apart, averaging 0.2999, 0.3749
    # or 0.5999
    profile = [low if hour % 2 == 0 else high for hour in range(24)]

    # WHEN its sentence is made
    sentence = day_sentence(profile)

    # THEN it is all day with the word of the band below the bound
    assert sentence == _all_day(word)


def test_spread_of_exactly_15_points_is_not_all_day() -> None:
    # GIVEN 20 hours at 0.4 and 20h-23h at 0.55: the spread is exactly 0.15
    profile = _high_at(_hours(20, 4), high=0.55, low=0.4)

    # WHEN its sentence is made
    sentence = day_sentence(profile)

    # THEN the four hours at 0.55 (from 0.49) are said, as often used: they average below 0.6
    assert sentence == _often_used("저녁 8시부터 자정까지")


def test_spread_just_below_15_points_is_all_day() -> None:
    # GIVEN 20 hours at 0.4 and 20h-23h at 0.5499: the spread is 0.1499
    profile = _high_at(_hours(20, 4), high=0.5499, low=0.4)

    # WHEN its sentence is made
    sentence = day_sentence(profile)

    # THEN it is all day at a mean of about 0.425
    assert sentence == _all_day("절반쯤 사용 중이에요")


# --- conclusion sentence: busy ---


def test_busy_for_10_hours_across_midnight_says_when_it_is_busy() -> None:
    # GIVEN 0.7 from 22h to 8h and 0.2 in the other hours
    # WHEN its sentence is made
    sentence = day_sentence(BUSY_22_TO_8)

    # THEN the busy run wraps past midnight and is underlined
    assert sentence == Sentence(
        kind=Kind.BUSY,
        text="밤 10시부터 아침 8시까지 붐벼요",
        highlight="밤 10시부터 아침 8시까지",
    )


def test_busy_for_2_hours_says_when_it_is_busy() -> None:
    # GIVEN 0.7 at 8h, 9h and 15h and 0.2 in the other hours: the longest busy run is 2 hours
    profile = _high_at([8, 9, 15])

    # WHEN its sentence is made
    sentence = day_sentence(profile)

    # THEN those two hours are said as busy
    assert sentence == _busy("아침 8시부터 아침 10시까지")


def test_busy_for_11_hours_says_when_it_is_quiet_instead() -> None:
    # GIVEN 0.7 from 11h for 11 hours and 0.2 from 22h for 13 hours
    profile = _high_at(_hours(11, 11))

    # WHEN its sentence is made
    sentence = day_sentence(profile)

    # THEN busy is the usual state: the quiet hours are said
    assert sentence == _quiet("밤 10시부터 낮 11시까지")


def test_busy_hours_averaging_below_30_percent_are_mostly_free() -> None:
    # GIVEN 0.2 from 14h to 17h, 0.3 from 18h to 20h and 0.0 elsewhere: high 0.3, low 0.0,
    # busy from 0.18, and the busy run 14h-21h averages 1.7 / 7 = 0.243
    profile: list[float | None] = [0.0] * 24
    for hour in range(14, 18):
        profile[hour] = 0.2
    for hour in range(18, 21):
        profile[hour] = 0.3

    # WHEN its sentence is made
    sentence = day_sentence(profile)

    # THEN it is not called busy but mostly free
    assert sentence == MOSTLY_FREE


# --- conclusion sentence: the word for the busy hours ---


def test_busy_hours_are_worded_by_their_mean_not_by_the_high_value() -> None:
    # GIVEN 0.5, 0.8, 0.8, 0.5 from 20h and 0.1 elsewhere: the high value (top two dropped) is
    # 0.5, busy from 0.34, and the four hours average 2.6 / 4 = 0.65
    profile = [0.1] * 20 + [0.5, 0.8, 0.8, 0.5]

    # WHEN its sentence is made
    sentence = day_sentence(profile)

    # THEN the mean of 60% or more makes it busy
    assert sentence == _busy("저녁 8시부터 자정까지")


def test_busy_hours_averaging_exactly_60_percent_are_busy() -> None:
    # GIVEN 0.6 for ten hours from 22h and 0.2 elsewhere (ten times 0.6 adds up to just below 6
    # in floating point)
    profile = _high_at(_hours(22, 10), high=0.6)

    # WHEN its sentence is made
    sentence = day_sentence(profile)

    # THEN the bound belongs to the busy side
    assert sentence == _busy("밤 10시부터 아침 8시까지")


def test_busy_hours_averaging_just_below_60_percent_are_often_used() -> None:
    # GIVEN 0.5999 for ten hours from 22h and 0.2 elsewhere
    profile = _high_at(_hours(22, 10), high=0.5999)

    # WHEN its sentence is made
    sentence = day_sentence(profile)

    # THEN the word is softer, but the kind is still busy and the hours are underlined
    assert sentence == Sentence(
        kind=Kind.BUSY,
        text="밤 10시부터 아침 8시까지 이용이 많아요",
        highlight="밤 10시부터 아침 8시까지",
    )


def test_busy_hours_averaging_exactly_30_percent_are_often_used_not_mostly_free() -> None:
    # GIVEN 0.3 for ten hours from 22h and 0.1 elsewhere (ten times 0.3 adds up to just below 3
    # in floating point)
    profile = _high_at(_hours(22, 10), high=0.3, low=0.1)

    # WHEN its sentence is made
    sentence = day_sentence(profile)

    # THEN the hours are said as often used
    assert sentence == _often_used("밤 10시부터 아침 8시까지")


# --- conclusion sentence: quiet and the rest ---


def test_quiet_for_10_hours_says_when_it_is_quiet() -> None:
    # GIVEN 0.2 from 11h to 21h and 0.7 for the 14 other hours
    # WHEN its sentence is made
    sentence = day_sentence(QUIET_11_TO_21)

    # THEN the quiet run is said and underlined
    assert sentence == Sentence(
        kind=Kind.QUIET,
        text="낮 11시부터 밤 9시까지 한가해요",
        highlight="낮 11시부터 밤 9시까지",
    )


def test_quiet_for_2_hours_says_when_it_is_quiet() -> None:
    # GIVEN 0.2 at 3h, 4h and 10h and 0.7 elsewhere: the longest busy run is 16 hours (11h-3h)
    # and the longest quiet run is 2 hours
    profile = _high_at([3, 4, 10], high=LOW, low=HIGH)

    # WHEN its sentence is made
    sentence = day_sentence(profile)

    # THEN those two hours are said as quiet
    assert sentence == _quiet("새벽 3시부터 새벽 5시까지")


def test_quiet_sentence_keeps_its_word_when_the_other_hours_are_below_60_percent() -> None:
    # GIVEN 0.2 from 11h to 21h and 0.5 for the 14 other hours
    profile = _high_at(_hours(21, 14), high=0.5)

    # WHEN its sentence is made
    sentence = day_sentence(profile)

    # THEN the quiet hours are said as quiet
    assert sentence == _quiet("낮 11시부터 밤 9시까지")


def test_neither_busy_nor_quiet_hours_is_all_day() -> None:
    # GIVEN hours alternating between 0.2 and 0.6: every busy and quiet run is one hour long
    profile = [0.2 if hour % 2 == 0 else 0.6 for hour in range(24)]

    # WHEN its sentence is made
    sentence = day_sentence(profile)

    # THEN it is all day, said by the mean 0.4
    assert sentence == _all_day("절반쯤 사용 중이에요")


# --- conclusion sentence: runs ---


def test_of_two_runs_of_the_same_length_the_earlier_one_is_said() -> None:
    # GIVEN 0.7 from 2h to 4h and from 14h to 16h, 0.2 elsewhere
    profile = _high_at([2, 3, 4, 14, 15, 16])

    # WHEN its sentence is made
    sentence = day_sentence(profile)

    # THEN the run starting at 2h is said
    assert sentence == _busy("새벽 2시부터 새벽 5시까지")


def test_hour_without_a_value_breaks_a_run() -> None:
    # GIVEN 0.7 from 8h to 17h except no value at 12h, and 0.2 elsewhere
    profile = _high_at(_hours(8, 10))
    profile[12] = None

    # WHEN its sentence is made
    sentence = day_sentence(profile)

    # THEN the run is cut at 12h: the longer part, 13h-17h, is said
    assert sentence == _busy("낮 1시부터 저녁 6시까지")


# --- conclusion sentence: names of hours ---


@pytest.mark.parametrize(
    ("hour", "name"),
    [
        (0, "자정"),
        (1, "새벽 1시"),
        (6, "아침 6시"),
        (11, "낮 11시"),
        (12, "낮 12시"),
        (13, "낮 1시"),
        (17, "저녁 5시"),
        (21, "밤 9시"),
    ],
)
def test_hour_is_named_by_its_part_of_the_day_on_a_12_hour_clock(hour: int, name: str) -> None:
    # GIVEN a busy run of three hours from the hour
    profile = _high_at(_hours(hour, 3))

    # WHEN its sentence is made
    sentence = day_sentence(profile)

    # THEN the run starts with the hour's name
    assert sentence.kind is Kind.BUSY
    assert sentence.highlight is not None
    assert sentence.highlight.startswith(f"{name}부터 ")


def test_run_ending_at_24h_ends_at_midnight() -> None:
    # GIVEN a busy run from 21h to 24h
    profile = _high_at(_hours(21, 3))

    # WHEN its sentence is made
    sentence = day_sentence(profile)

    # THEN it ends at midnight
    assert sentence == _busy("밤 9시부터 자정까지")


# --- conclusion ---


def test_out_of_service_station_has_only_the_out_of_service_sentence_even_with_a_pattern() -> None:
    # GIVEN profiles that would say something
    profiles = Profiles(weekday=BUSY_22_TO_8, weekend=QUIET_11_TO_21, week=BUSY_22_TO_8)

    # WHEN the conclusion of an out-of-service station is made
    result = conclusion(profiles, out_of_service=True)

    # THEN all is the out_of_service sentence and the other two are None
    assert result == Conclusion(all=OUT_OF_SERVICE, weekday=None, weekend=None)


def test_no_profiles_give_no_data_in_all() -> None:
    # GIVEN no profiles (no aggregate)
    # WHEN the conclusion is made
    result = conclusion(None, out_of_service=False)

    # THEN all is the no_data sentence
    assert result == Conclusion(all=NO_DATA, weekday=None, weekend=None)


def test_weekday_and_weekend_both_without_data_give_no_data_even_with_a_week_profile() -> None:
    # GIVEN weekday and weekend profiles without values and a week profile that is busy
    profiles = Profiles(weekday=[None] * 24, weekend=[None] * 24, week=BUSY_22_TO_8)

    # WHEN the conclusion is made
    result = conclusion(profiles, out_of_service=False)

    # THEN all is the no_data sentence
    assert result == Conclusion(all=NO_DATA, weekday=None, weekend=None)


def test_same_kind_on_weekdays_and_weekends_gives_one_sentence_from_the_week() -> None:
    # GIVEN weekdays and weekends both mostly free, and a week profile busy from 22h to 8h
    profiles = Profiles(weekday=ALL_FREE, weekend=ALL_FREE, week=BUSY_22_TO_8)

    # WHEN the conclusion is made
    result = conclusion(profiles, out_of_service=False)

    # THEN only all is there, made from the week, without "평일은"
    assert result == Conclusion(all=_busy("밤 10시부터 아침 8시까지"), weekday=None, weekend=None)


def test_both_busy_with_start_2_hours_apart_and_the_same_end_give_one_sentence() -> None:
    # GIVEN weekdays busy 22h-8h, weekends busy 0h-8h and the week busy 23h-8h
    profiles = Profiles(
        weekday=BUSY_22_TO_8,
        weekend=_high_at(_hours(0, 8)),
        week=_high_at(_hours(23, 9)),
    )

    # WHEN the conclusion is made
    result = conclusion(profiles, out_of_service=False)

    # THEN it is one sentence from the week
    assert result == Conclusion(all=_busy("밤 11시부터 아침 8시까지"), weekday=None, weekend=None)


def test_both_busy_with_start_3_hours_apart_give_two_sentences() -> None:
    # GIVEN weekdays busy 22h-8h and weekends busy 1h-8h
    profiles = Profiles(
        weekday=BUSY_22_TO_8, weekend=_high_at(_hours(1, 7)), week=_high_at(_hours(23, 9))
    )

    # WHEN the conclusion is made
    result = conclusion(profiles, out_of_service=False)

    # THEN weekdays and weekends each have their own sentence
    assert result == Conclusion(
        all=None,
        weekday=Sentence(
            kind=Kind.BUSY,
            text="평일은 밤 10시부터 아침 8시까지 붐벼요",
            highlight="밤 10시부터 아침 8시까지",
        ),
        weekend=Sentence(
            kind=Kind.BUSY,
            text="주말은 새벽 1시부터 아침 8시까지 붐벼요",
            highlight="새벽 1시부터 아침 8시까지",
        ),
    )


def test_both_busy_with_end_3_hours_apart_give_two_sentences() -> None:
    # GIVEN weekdays busy 22h-8h and weekends busy 22h-5h
    profiles = Profiles(
        weekday=BUSY_22_TO_8, weekend=_high_at(_hours(22, 7)), week=_high_at(_hours(22, 9))
    )

    # WHEN the conclusion is made
    result = conclusion(profiles, out_of_service=False)

    # THEN the same start is not enough: there are two sentences
    assert result.all is None
    assert result.weekday is not None
    assert result.weekend is not None
    assert result.weekday.text == "평일은 밤 10시부터 아침 8시까지 붐벼요"
    assert result.weekend.text == "주말은 밤 10시부터 새벽 5시까지 붐벼요"


def test_starts_at_23h_and_1h_are_2_hours_apart_around_midnight() -> None:
    # GIVEN weekdays busy 23h-8h and weekends busy 1h-8h
    profiles = Profiles(
        weekday=_high_at(_hours(23, 9)), weekend=_high_at(_hours(1, 7)), week=BUSY_22_TO_8
    )

    # WHEN the conclusion is made
    result = conclusion(profiles, out_of_service=False)

    # THEN they are 2 hours apart, not 22: one sentence from the week
    assert result == Conclusion(all=_busy("밤 10시부터 아침 8시까지"), weekday=None, weekend=None)


def test_different_kinds_give_a_weekday_and_a_weekend_sentence_and_no_all() -> None:
    # GIVEN weekdays busy 22h-8h and weekends quiet 11h-21h
    profiles = Profiles(weekday=BUSY_22_TO_8, weekend=QUIET_11_TO_21, week=BUSY_22_TO_8)

    # WHEN the conclusion is made
    result = conclusion(profiles, out_of_service=False)

    # THEN each starts with its group's word, which the underline leaves out
    assert result == Conclusion(
        all=None,
        weekday=Sentence(
            kind=Kind.BUSY,
            text="평일은 밤 10시부터 아침 8시까지 붐벼요",
            highlight="밤 10시부터 아침 8시까지",
        ),
        weekend=Sentence(
            kind=Kind.QUIET,
            text="주말은 낮 11시부터 밤 9시까지 한가해요",
            highlight="낮 11시부터 밤 9시까지",
        ),
    )


def test_weekday_sentence_says_often_used_after_its_lead_word() -> None:
    # GIVEN weekdays at 0.5 from 22h to 8h (0.2 elsewhere) and weekends quiet 11h-21h
    often_used = _high_at(_hours(22, 10), high=0.5)
    profiles = Profiles(weekday=often_used, weekend=QUIET_11_TO_21, week=often_used)

    # WHEN the conclusion is made
    result = conclusion(profiles, out_of_service=False)

    # THEN the weekday sentence has the same softer word, and the underline leaves out "평일은"
    assert result.all is None
    assert result.weekday == Sentence(
        kind=Kind.BUSY,
        text="평일은 밤 10시부터 아침 8시까지 이용이 많아요",
        highlight="밤 10시부터 아침 8시까지",
    )


@pytest.mark.parametrize(
    ("profile", "word"),
    [(RATHER_FREE, "여유 있는 편이에요"), (HALF_USED, "절반쯤 사용 중이에요")],
    ids=["mean-0.35", "mean-0.45"],
)
def test_all_day_weekday_sentence_in_a_middle_band_carries_its_lead_word(
    profile: Profile, word: str
) -> None:
    # GIVEN weekdays flat at a mean of 0.35 or 0.45 and weekends quiet from 11h to 21h
    profiles = Profiles(weekday=profile, weekend=QUIET_11_TO_21, week=profile)

    # WHEN the conclusion is made
    result = conclusion(profiles, out_of_service=False)

    # THEN the weekday sentence starts with "평일은" and has nothing to underline
    assert result.all is None
    assert result.weekday == Sentence(
        kind=Kind.ALL_DAY, text=f"평일은 하루 종일 {word}", highlight=None
    )


@pytest.mark.parametrize(
    ("profile", "word"),
    [(RATHER_FREE, "여유 있는 편이에요"), (HALF_USED, "절반쯤 사용 중이에요")],
    ids=["mean-0.35", "mean-0.45"],
)
def test_all_day_weekend_sentence_in_a_middle_band_carries_its_lead_word(
    profile: Profile, word: str
) -> None:
    # GIVEN weekdays busy from 22h to 8h and weekends flat at a mean of 0.35 or 0.45
    profiles = Profiles(weekday=BUSY_22_TO_8, weekend=profile, week=BUSY_22_TO_8)

    # WHEN the conclusion is made
    result = conclusion(profiles, out_of_service=False)

    # THEN the weekend sentence starts with "주말은" and has nothing to underline
    assert result.all is None
    assert result.weekend == Sentence(
        kind=Kind.ALL_DAY, text=f"주말은 하루 종일 {word}", highlight=None
    )


@pytest.mark.parametrize(
    ("week_rate", "expected"),
    [
        (0.6143, _busy("밤 10시부터 아침 8시까지")),
        (0.5571, _often_used("밤 10시부터 아침 8시까지")),
    ],
    ids=["week-from-60", "week-below-60"],
)
def test_weekdays_from_60_and_weekends_below_give_one_sentence_worded_by_the_week(
    week_rate: float, expected: Sentence
) -> None:
    # GIVEN the same busy hours, weekdays averaging 0.7 and weekends 0.4, and a week profile on
    # either side of 0.6
    hours = _hours(22, 10)
    profiles = Profiles(
        weekday=_high_at(hours, high=0.7),
        weekend=_high_at(hours, high=0.4),
        week=_high_at(hours, high=week_rate),
    )

    # WHEN the conclusion is made
    result = conclusion(profiles, out_of_service=False)

    # THEN the different words do not split it: one sentence, its word from the week's mean
    assert result == Conclusion(all=expected, weekday=None, weekend=None)


def test_only_weekdays_without_data_give_two_sentences() -> None:
    # GIVEN weekdays without values and weekends mostly free
    profiles = Profiles(weekday=[None] * 24, weekend=ALL_FREE, week=ALL_FREE)

    # WHEN the conclusion is made
    result = conclusion(profiles, out_of_service=False)

    # THEN the weekday sentence says there is not enough record
    assert result == Conclusion(
        all=None,
        weekday=Sentence(
            kind=Kind.NO_DATA, text="평일은 아직 기록이 충분하지 않아요", highlight=None
        ),
        weekend=Sentence(kind=Kind.MOSTLY_FREE, text="주말은 거의 늘 여유 있어요", highlight=None),
    )


# --- day_sentence ---


@pytest.mark.parametrize(
    "profile",
    [BUSY_22_TO_8, QUIET_11_TO_21, ALL_FREE, HALF_USED, [None] * 24],
    ids=["busy", "quiet", "mostly-free", "all-day", "no-data"],
)
def test_day_sentence_follows_the_conclusion_rule_without_a_lead_word(profile: Profile) -> None:
    # GIVEN a profile of one day
    # WHEN its day sentence is made
    sentence = day_sentence(profile)

    # THEN it is the sentence the conclusion gives when every group has that profile, and it
    # starts with neither "평일은" nor "주말은"
    same = conclusion(
        Profiles(weekday=profile, weekend=profile, week=profile), out_of_service=False
    )
    assert sentence == same.all
    assert not sentence.text.startswith(("평일은", "주말은"))


# --- the legend's word ---


def test_no_sentence_uses_the_legend_name_of_the_middle_level() -> None:
    # GIVEN days swinging 0.05 around every mean from 5% to 95%, a busy, a quiet and an unknown
    # day, and stations of 1 to 9 chargers at every rate
    days: list[Profile] = [[(mean - 5) / 100, (mean + 5) / 100] * 12 for mean in range(5, 96)]
    days += [BUSY_22_TO_8, QUIET_11_TO_21, [None] * 24]

    # WHEN every sentence is made
    sentences = [day_sentence(day) for day in days]
    sentences += [
        summary(out_of_service=False, rate=rate / 100, charger_count=count)
        for rate in range(101)
        for count in range(1, 10)
    ]
    sentences.append(summary(out_of_service=True, rate=None, charger_count=4))

    # THEN every kind is among them and none says "보통이에요", which names a colour on the web
    assert {sentence.kind for sentence in sentences} == set(Kind)
    assert [sentence.text for sentence in sentences if "보통이에요" in sentence.text] == []


# --- Kind ---


def test_kind_values_are_the_contract_strings() -> None:
    # GIVEN the kinds of sentence this module makes
    # WHEN their values are read
    values = {kind.value for kind in Kind}

    # THEN they are exactly the eight strings the API has promised
    assert values == {
        "free",
        "no_data",
        "out_of_service",
        "busy",
        "quiet",
        "mostly_free",
        "mostly_full",
        "all_day",
    }
    assert (
        Kind.FREE,
        Kind.NO_DATA,
        Kind.OUT_OF_SERVICE,
        Kind.BUSY,
        Kind.QUIET,
        Kind.MOSTLY_FREE,
        Kind.MOSTLY_FULL,
        Kind.ALL_DAY,
    ) == (
        "free",
        "no_data",
        "out_of_service",
        "busy",
        "quiet",
        "mostly_free",
        "mostly_full",
        "all_day",
    )
