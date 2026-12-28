import pytest

from stations.restrictions import Restriction, RestrictionKind, restriction, restriction_kind

# What an operator wrote about who may use a station is sorted into one of six kinds, and each kind
# has one sentence (web-design.md section 7, "이용 제한의 문장"). The texts are production values of
# mart.station.limit_detail, except the blank ones, those with a tab or a line break and those
# said to be made up.

VEHICLES = RestrictionKind.VEHICLES
RESIDENTS = RestrictionKind.RESIDENTS
STAFF = RestrictionKind.STAFF
OUTSIDERS = RestrictionKind.OUTSIDERS
FACILITY = RestrictionKind.FACILITY
OTHER = RestrictionKind.OTHER

SENTENCES = {
    VEHICLES: "버스나 택시 같은 지정 차량만 이용할 수 있어요",
    RESIDENTS: "거주자만 이용할 수 있어요",
    STAFF: "직원과 관계자만 이용할 수 있어요",
    OUTSIDERS: "외부인은 이용할 수 없어요",
    FACILITY: "시설 사정에 따라 이용이 제한될 수 있어요",
    OTHER: "이용이 제한된 곳이에요",
}

TYPICAL = [
    ("버스전용(단독충전)", VEHICLES),
    ("거주자외 출입제한", RESIDENTS),
    ("입주민 전용", RESIDENTS),
    ("입주자외 출입제한 (긴급상황 이용가능)", RESIDENTS),
    ("거주지역 출입제한", RESIDENTS),
    ("공동주택으로 이용 제한될 수 있음", RESIDENTS),
    ("공동주택으로 입주민 외 이용자 제한 있을 수 있음.", RESIDENTS),
    ("아파트", RESIDENTS),
    ("입주자 전용", RESIDENTS),
    # Misspelled by the operator
    ("거주자 외 이용부가", RESIDENTS),
    ("거주자 외 출입제안", RESIDENTS),
    ("관계자 외 출입제한", STAFF),
    ("임직원 외 출입제한", STAFF),
    ("직원 및 업무용차량 출입 제한", STAFF),
    ("관공서 차량 충전용", STAFF),
    ("내부용", STAFF),
    ("업무용 차량 및 임직원 차량만 출입 가능", STAFF),
    ("학교 교직원으로 제한", STAFF),
    ("관용차 전용", STAFF),
    ("(관용차 전용)", STAFF),
    ("소방서관용차 전용", STAFF),
    ("입주사 전용", STAFF),
    ("시설 근무자외 충전제한", STAFF),
    ("시설 관계자 전용", STAFF),
    ("관계자외 시설 이용 제한될 수 있음.", STAFF),
    ("외부인 사용불가", OUTSIDERS),
    ("외부인 이용불가", OUTSIDERS),
    ("비개방", OUTSIDERS),
    ("비공용", OUTSIDERS),
    ("미개방/외부인 사용불가", OUTSIDERS),
    ("시설 상황에 따라 이용이 제한될 수 있음", FACILITY),
    ("해당 시설 정책에 따라 이용이 불가할 수 있습니다.", FACILITY),
]

SPACING = [
    ("외부인 사용 불가", OUTSIDERS),
    ("외부인사용불가", OUTSIDERS),
    ("외부인 사용불가", OUTSIDERS),
    ("거주자외출입제한", RESIDENTS),
    ("거주자 외 출입 제한", RESIDENTS),
    ("시설상황에 따라 이용이 제한될 수 있음", FACILITY),
    ("  거주자외 출입제한\n", RESIDENTS),
    ("시설 상황에\r\n따라 이용이\t제한될 수 있음", FACILITY),
    # A line break inside the word itself
    ("외부\n인 사용불가", OUTSIDERS),
]

ORDER = [
    # A vehicle and a word about the facility
    ("버스전용 충전시설(Combo2)", VEHICLES),
    ("전기버스 전용 충전시설로 승용차 이용이 제한 될 수 있음", VEHICLES),
    # A vehicle and outsiders
    ("차고지로 외부인 사용이 불가합니다.", VEHICLES),
    ("택시차고지, 운수사 전용 사용으로 외부인 출입 제한", VEHICLES),
    ("[비공용]버스전용충전기", VEHICLES),
    # A vehicle and the people who work there
    ("버스전용충전기로 이용이 제한될 수 있음, 운수업 종사자 외 출입제한", VEHICLES),
    # Residents and the facility
    ("시설 상황에 따라 이용이 제한될 수 있음, 거주자외 출입제한", RESIDENTS),
    ("시설 상황에 따라 이용이 제한될 수 있음. 거주자외 출입제한", RESIDENTS),
    # Residents and outsiders
    ("비개방(아파트주민전용)", RESIDENTS),
    ("비개방(거주자외 출입제한)", RESIDENTS),
    ("실내(부분개방)_거주자외 출입제한", RESIDENTS),
    # Staff and outsiders
    ("비개방(관용차 전용)", STAFF),
    ("비개방(업무차량전용)", STAFF),
    ("비개방(교직원전용)", STAFF),
    ("비개방(직원전용)", STAFF),
    ("기업체 사옥으로 외부차량 진입금지", STAFF),
    ("비공개(임직원 전용)", STAFF),
    ("직원 전용, 외부인 사용불가", STAFF),
    ("학교직원용으로 외부인의 충전이용이 제한됩니다", STAFF),
]

STATES_A_TIME = [
    # Names residents too, but the station is open to everyone in the daytime
    ("18시 이후 및 주말, 공휴일에는 입주민 외 전기자동차 충전 불가", OTHER),
    ("18:00시 이후 및 주말 이용 불가", OTHER),
    ("개방: 평일 09:00~18:00", OTHER),
    ("09:00~22:00만 이용가능", OTHER),
    ("평일(09~18시까지)/주말,공휴일(미운영)", OTHER),
    ("업무 시간 사용 가능", OTHER),
    ("평일만 이용가능", OTHER),
    ("매장영업시간만 충전가능", OTHER),
]

NAMES_VISITORS = [
    ("비개방(직원및방문객만 이용가능)", OTHER),
    ("비개방(직원및방문객 이용가능)", OTHER),
    ("직원 및 방문객 사용", OTHER),
    ("직원 및 방문객 사용가능", OTHER),
    ("방문자외 출입제한", OTHER),
    ("방문객 외 출입제한", OTHER),
    ("매장/시설 이용고객만 사용가능", OTHER),
]

# Made up: what the rules say about words that no production text tells apart
MADE_UP = [
    ("평일에는 버스전용", OTHER),
    ("심야 거주자 외 이용불가", OTHER),
    ("주중 외부인 사용불가", OTHER),
    ("근무시간 외 직원 전용", OTHER),
    # Visitors and customers stop before every kind that says "only"
    ("버스 및 방문객 이용가능", OTHER),
    ("입주민 및 방문객 사용가능", OTHER),
    ("아파트 방문객 이용가능", OTHER),
    ("직원 및 방문자 사용가능", OTHER),
    ("고객 및 직원 사용가능", OTHER),
    # The staff are whom to ask, not who may use it
    ("직원에게 문의 후 이용가능", OTHER),
    # Says less than it could: with residents first, the texts above would turn visitors away
    ("거주자 전용, 방문객 이용불가", OTHER),
    # A number before "시설" is not an hour, with or without a space between them
    ("제1시설 거주자외 출입제한", RESIDENTS),
    ("주차장2 시설 상황에 따라 제한", FACILITY),
    # What depends on the facility is not closed to everyone but the staff, nor to every outsider
    ("관공서 사정에 따라 이용 제한", FACILITY),
    ("시설 상황에 따라 외부인 이용불가", FACILITY),
    ("비공개", OUTSIDERS),
]

# The sentence of the kind does not fit the text. Known and accepted (web-design.md section 7): they
# are here so that a change of the rules shows, not because the sentence is right
KNOWN_MISFITS = [
    ("입주민우선사용", RESIDENTS),
    ("택시차고지 차량이 다수로 이용이 어려울수 있음", VEHICLES),
    # Made up: "24시간" is read as an hour, so the text about outsiders is not told
    ("24시간 외부인 사용불가", OTHER),
]

DEPENDS_ON_THE_FACILITY = [
    ("소방서 사정에 따라 제한", FACILITY),
    ("체육센터 운영에따라 제한됨", FACILITY),
    ("주민센터주차장 여건에 따라 출입제한 가능", FACILITY),
    ("해당 시설 정책에 따라 이용이 불가 할 수 있습니다.", FACILITY),
    ("관리 시설에 따른 이용 제한이 있을 수 있음", FACILITY),
    ("현장상황에 따라 제한될 수 있음", FACILITY),
    ("기관 상황에따라 통제", FACILITY),
    ("상황에 따라 이용이 제한될 수 있음", FACILITY),
    ("시설 상황에 따라 이용제한", FACILITY),
    # Cut off by the operator
    ("시설 상황에 따라 이용이 제한될 수 있", FACILITY),
]

NO_KNOWN_WORD = [
    # "~에 따라", but not on something about the facility
    ("오피스텔 이용자 여부에 따라 제한될 수 있음", OTHER),
    (".", OTHER),
    ("Y(부분제한)", OTHER),
    ("회원전용", OTHER),
    # Tenants of a shop do not live there
    ("마트(쇼핑몰) 이용자, 상가 입주자로 사용 제한", OTHER),
    # Those who use the facility, which is not up to the facility
    ("금융기관 시설 이용자로 제한", OTHER),
    ("시설 사용자 외 이용이 제한될 수 있음", OTHER),
    ("출구1층", OTHER),
    ("누구나 사용가능", OTHER),
    ("02-901-5100에 출입 요청 후 사용가능", OTHER),
    ("RFID 카드만 가능", OTHER),
]

NO_TEXT = [(None, OTHER), ("", OTHER), ("   ", OTHER), (" \t\r\n", OTHER)]

ALL_TEXTS = [
    *TYPICAL,
    *SPACING,
    *ORDER,
    *STATES_A_TIME,
    *NAMES_VISITORS,
    *MADE_UP,
    *KNOWN_MISFITS,
    *DEPENDS_ON_THE_FACILITY,
    *NO_KNOWN_WORD,
    *NO_TEXT,
]


# --- restriction_kind ---


@pytest.mark.parametrize(("detail", "kind"), TYPICAL)
def test_typical_text_of_an_operator_gives_its_kind(detail: str, kind: RestrictionKind) -> None:
    # GIVEN a text that many operators write
    # WHEN it is sorted
    result = restriction_kind(detail)

    # THEN it is of the kind that says who may use the station
    assert result is kind


@pytest.mark.parametrize(("detail", "kind"), SPACING)
def test_spaces_and_line_breaks_do_not_change_the_kind(detail: str, kind: RestrictionKind) -> None:
    # GIVEN the same words with other spaces between, around or inside them
    # WHEN the text is sorted
    result = restriction_kind(detail)

    # THEN the words are still found
    assert result is kind


@pytest.mark.parametrize(("detail", "kind"), ORDER)
def test_text_with_words_of_two_kinds_is_of_the_kind_that_is_tried_first(
    detail: str, kind: RestrictionKind
) -> None:
    # GIVEN a text with words of more than one kind
    # WHEN it is sorted
    result = restriction_kind(detail)

    # THEN the first of vehicles, residents, facility, staff and outsiders wins
    assert result is kind


@pytest.mark.parametrize(("detail", "kind"), STATES_A_TIME)
def test_text_that_states_a_time_is_other_whoever_it_names(
    detail: str, kind: RestrictionKind
) -> None:
    # GIVEN a text whose condition is when the station may be used
    # WHEN it is sorted
    result = restriction_kind(detail)

    # THEN it is not said to be closed to those who may use it at another hour
    assert result is kind


@pytest.mark.parametrize(
    "when",
    [
        "9시 이후",
        "18:00 이후",
        "평일",
        "주중",
        "주말",
        "휴일",
        "공휴일",
        "야간",
        "심야",
        "영업시간 외",
        "운영시간 외",
        "업무시간 외",
        "근무시간 외",
    ],
)
def test_each_word_of_time_comes_before_residents(when: str) -> None:
    # GIVEN a made-up text that closes the station to all but residents at some time only
    # WHEN it is sorted
    result = restriction_kind(f"{when} 입주민 외 이용불가")

    # THEN the time alone is enough to make it other
    assert result is OTHER


@pytest.mark.parametrize(("detail", "kind"), NAMES_VISITORS)
def test_text_that_names_visitors_or_customers_is_other_even_with_staff(
    detail: str, kind: RestrictionKind
) -> None:
    # GIVEN a text about people who come to visit or to buy
    # WHEN it is sorted
    result = restriction_kind(detail)

    # THEN it is not said to be for the staff only
    assert result is kind


@pytest.mark.parametrize(("detail", "kind"), MADE_UP)
def test_rules_hold_for_words_no_production_text_tells_apart(
    detail: str, kind: RestrictionKind
) -> None:
    # GIVEN a made-up text for a word or an order the production texts leave open
    # WHEN it is sorted
    result = restriction_kind(detail)

    # THEN it follows the order: time, visitors, vehicles, residents, facility, staff, outsiders
    assert result is kind


@pytest.mark.parametrize(("detail", "kind"), KNOWN_MISFITS)
def test_known_misfits_stay_where_they_are(detail: str, kind: RestrictionKind) -> None:
    # GIVEN a text whose sentence is known not to fit
    # WHEN it is sorted
    result = restriction_kind(detail)

    # THEN it is of the kind that was accepted for it
    assert result is kind


@pytest.mark.parametrize(("detail", "kind"), DEPENDS_ON_THE_FACILITY)
def test_text_that_leaves_it_to_the_facility_is_facility(
    detail: str, kind: RestrictionKind
) -> None:
    # GIVEN a text saying that it depends on the state, policy or running of the place
    # WHEN it is sorted
    result = restriction_kind(detail)

    # THEN it is facility, whatever the place is called
    assert result is kind


@pytest.mark.parametrize(("detail", "kind"), NO_KNOWN_WORD)
def test_text_without_a_known_word_is_other(detail: str, kind: RestrictionKind) -> None:
    # GIVEN a text that tells nothing the five kinds cover
    # WHEN it is sorted
    result = restriction_kind(detail)

    # THEN no kind is guessed
    assert result is kind


@pytest.mark.parametrize(
    ("detail", "kind"), NO_TEXT, ids=["none", "empty", "spaces", "tab-and-line-break"]
)
def test_no_text_is_other(detail: str | None, kind: RestrictionKind) -> None:
    # GIVEN a restricted station whose operator wrote nothing
    # WHEN it is sorted
    result = restriction_kind(detail)

    # THEN it is other and not an error
    assert result is kind


# --- restriction ---


@pytest.mark.parametrize(("detail", "kind"), ALL_TEXTS)
def test_restriction_has_the_kind_of_the_text_and_the_sentence_of_that_kind(
    detail: str | None, kind: RestrictionKind
) -> None:
    # GIVEN any text an operator wrote
    # WHEN its restriction is made
    result = restriction(detail)

    # THEN it is our sentence for the kind, with nothing of the operator's text in it
    assert result == Restriction(kind=kind, text=SENTENCES[kind])
    assert result.kind is restriction_kind(detail)


def test_every_kind_has_a_sentence_of_its_own_in_the_tone_of_the_service() -> None:
    # GIVEN a text of every kind
    texts = {kind: restriction(detail).text for detail, kind in ALL_TEXTS}

    # WHEN their sentences are put side by side
    # THEN no kind is missing, no two say the same, and each ends in "요" without a period
    assert set(texts) == set(RestrictionKind)
    assert len(set(texts.values())) == len(RestrictionKind)
    assert [text for text in texts.values() if not text.endswith("요")] == []


# --- RestrictionKind ---


def test_kind_values_are_the_contract_strings() -> None:
    # GIVEN the kinds of restriction
    # WHEN their values are read
    values = {kind.name: kind.value for kind in RestrictionKind}

    # THEN they are exactly the six strings the API promises
    assert values == {
        "VEHICLES": "vehicles",
        "RESIDENTS": "residents",
        "STAFF": "staff",
        "OUTSIDERS": "outsiders",
        "FACILITY": "facility",
        "OTHER": "other",
    }
